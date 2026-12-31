"""Forex Bankmonitor v7. Direct publisher discovery, PDF parsing, date validation, dashboard and SMTP."""
import os, re, json, html, smtplib, logging
from io import BytesIO
from pathlib import Path
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from urllib.parse import urlparse, urljoin
from email.message import EmailMessage
import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader

logging.basicConfig(level=logging.INFO,format='%(levelname)s %(message)s')
NOW=datetime.now(ZoneInfo('Europe/Stockholm'))
CCY=['EUR','GBP','AUD','NZD','USD','CAD','CHF','JPY']
WATCH=[a+'/'+b for i,a in enumerate(CCY) for b in CCY[i+1:]]+['USD/SEK','EUR/SEK','DXY']
MAX_AGE=int(os.getenv('MAX_ARTICLE_AGE_DAYS','90'))
SOURCES={
 'ING':{'index':'https://think.ing.com/articles/','domains':['think.ing.com']},
 'UBS':{'index':'https://www.ubs.com/global/en/wealthmanagement/insights/fx-report.html','domains':['ubs.com']},
 'Deutsche Bank':{'index':'https://www.dbresearch.de/servlet/reweb2.ReWEB?rwsite=IE-PROD&rwnode=IE-PROD$RI_MAC','domains':['dbresearch.de','dbresearch.com']},
 'SEB':{'index':'https://research.sebgroup.com/macro-ficc/reports?reportType=%C3%96gat','domains':['research.sebgroup.com']}}
BACKUPS={
 'UBS':['https://www.ubs.com/global/en/wealthmanagement/insights/marketnews/article.4025276.html'],
 'Deutsche Bank':['https://www.dbresearch.com/PROD/IE-PROD/PROD0000000000659913.xhtml'],
 'SEB':['https://research.sebgroup.com/pdf/attachments/6Co6qY1vZE0bakd6WJG7y8JILZmq4q0LTugyyvVIIREB.pdf']}
FX=re.compile(r'\b(?:fx|forex|foreign exchange|currenc(?:y|ies)|dollar|usd|eur|yen|valuta\w*|kron\w*|sterling)\b',re.I)
MONTHS={'januari':1,'februari':2,'mars':3,'april':4,'maj':5,'juni':6,'juli':7,'augusti':8,'september':9,'oktober':10,'november':11,'december':12}
SESSION=requests.Session();SESSION.headers.update({'User-Agent':'Mozilla/5.0 (compatible; ForexBankmonitor/7)'})
def allowed(url,bank):
    host=(urlparse(url).hostname or '').lower()
    return urlparse(url).scheme=='https' and any(host==d or host.endswith('.'+d) for d in SOURCES[bank]['domains'])
def fetch(url):
    try:
        r=SESSION.get(url,timeout=22,stream=True);r.raise_for_status()
        size=0;chunks=[]
        for chunk in r.iter_content(65536):
            size+=len(chunk)
            if size>8_000_000:raise ValueError('document too large')
            chunks.append(chunk)
        r._content=b''.join(chunks)
        return r,None
    except (requests.RequestException,ValueError) as e:
        return None,type(e).__name__+': '+str(e)[:100]
def normalize_date(raw):
    if not raw:return None
    raw=str(raw).strip()
    try:
        d=datetime.fromisoformat(raw.replace('Z','+00:00')).date()
    except ValueError:
        d=None
    if d is None:
        m=re.search(r'\b(\d{1,2})\s+(januari|februari|mars|april|maj|juni|juli|augusti|september|oktober|november|december)[,\s]+(20\d{2})\b',raw,re.I)
        if m:
            try:d=datetime(int(m[3]),MONTHS[m[2].lower()],int(m[1])).date()
            except ValueError:pass
    if d and NOW.date()-timedelta(days=MAX_AGE)<=d<=NOW.date():return d.isoformat()
    return None
def find_pairs(text):
    t=text.upper();result=[]
    for p in WATCH:
        pattern=r'\bDXY\b|DOLLAR INDEX' if p=='DXY' else r'(?<![A-Z])'+re.escape(p).replace('/',r'\s*/?\s*')+r'(?![A-Z])'
        if re.search(pattern,t):result.append(p)
    return result
def read_item(bank,url):
    if not allowed(url,bank):return None,'wrong domain'
    response,error=fetch(url)
    if error:return None,error
    pdf=urlparse(url).path.lower().endswith('.pdf') or 'application/pdf' in response.headers.get('Content-Type','').lower()
    if pdf:
        try:
            reader=PdfReader(BytesIO(response.content),strict=False)
            if reader.is_encrypted:return None,'encrypted PDF'
            # First pages contain issue date; other pages contain currency discussion.
            pages=[p.extract_text() or '' for p in list(reader.pages)[:12]]
            text='\n'.join(pages)
            if len(text.strip())<100:return None,'PDF lacks extractable text (OCR needed)'
            head=' '.join(pages[:2])[:4500]
            date=None
            for m in re.finditer(r'\b\d{1,2}\s+(?:'+ '|'.join(MONTHS)+r')[,\s]+20\d{2}\b',head,re.I):
                date=normalize_date(m.group());
                if date:break
            title='Ögat: SEB Research' if bank=='SEB' else bank+' PDF FX Research'
            summary=re.sub(r'\s+',' ',text[:500])
        except Exception as e:return None,'PDF parse error: '+type(e).__name__
    else:
        if 'html' not in response.headers.get('Content-Type','').lower():return None,'unsupported content type'
        soup=BeautifulSoup(response.text[:900000],'html.parser')
        h=soup.select_one('h1') or soup.title
        title=h.get_text(' ',strip=True) if h else 'FX research'
        desc=soup.select_one('meta[name="description"]') or soup.select_one('meta[property="og:description"]')
        summary=(desc.get('content','') if desc else '')[:500]
        text=soup.get_text(' ',strip=True)[:6000]
        vals=[]
        for selector,attr in [('meta[property="article:published_time"]','content'),('meta[name="date"]','content'),('meta[name="datePublished"]','content'),('time[datetime]','datetime')]:
            vals.extend(tag.get(attr,'') for tag in soup.select(selector))
        for tag in soup.select('script[type="application/ld+json"]'):
            try:
                obj=json.loads(tag.get_text());nodes=obj if isinstance(obj,list) else [obj]
                for node in nodes:
                    if isinstance(node,dict):vals.append(node.get('datePublished',''))
            except (ValueError,TypeError):pass
        date=next((d for v in vals if (d:=normalize_date(v))),None)
    if not FX.search(title+' '+summary+' '+text[:3000]):return None,'not FX'
    if not date:return None,'no verifiable recent publication date'
    return {'bank':bank,'title':title,'date':date,'url':url,'summary':summary,'pairs':find_pairs(title+' '+summary+' '+text[:3000]),'format':'PDF' if pdf else 'HTML'},None
def discover(bank):
    cfg=SOURCES[bank];candidates=[];issues=[]
    response,error=fetch(cfg['index'])
    if error:issues.append('index: '+error)
    else:
        soup=BeautifulSoup(response.text[:900000],'html.parser')
        for a in soup.select('a[href]'):
            link=urljoin(cfg['index'],a['href']).split('#')[0]
            if not allowed(link,bank):continue
            path=urlparse(link).path.lower();label=a.get_text(' ',strip=True)
            relevant=(bank=='ING' and ('/articles/fx-daily-' in path or '/articles/fx-outlook-' in path)) or (bank=='UBS' and ('/marketnews/article.' in path or '/house-view/daily/' in path) and FX.search(label)) or (bank=='Deutsche Bank' and ('.xhtml' in path or '/prod/' in path) and FX.search(label)) or (bank=='SEB' and '/pdf/attachments/' in path)
            if relevant:candidates.append(link)
    found=[];seen=set()
    for link in candidates[:12]+BACKUPS.get(bank,[]):
        if link in seen:continue
        seen.add(link)
        item,reason=read_item(bank,link)
        if item:found.append(item)
        else:issues.append(reason)
    # A historical PDF is not an up-to-date forecast.
    status=f'{len(found)} aktuella daterade FX-källor; '+(', '.join(dict.fromkeys(issues)) if issues else 'OK')
    return found,status
rows=[];status={}
for bank in SOURCES:
    found,state=discover(bank);rows.extend(found);status[bank]=state
    logging.info('%s: %s',bank,state)
site=Path('site');site.mkdir(exist_ok=True)
parts=['<!doctype html><html lang="sv"><meta charset="utf-8"><title>Forex Bankmonitor v7</title><style>body{font:16px system-ui;max-width:900px;margin:auto;padding:24px;background:#f5f7fa}section{background:white;padding:20px;margin:16px 0;border-radius:12px}article{border-top:1px solid #ddd;padding:12px 0}</style><h1>Forex Bankmonitor v7</h1><p>28 G8-korsningar, USD/SEK, EUR/SEK, DXY. Endast verifierat daterade FX-källor.</p>']
for bank in SOURCES:
    parts.append('<section><h2>'+html.escape(bank)+'</h2><p>'+html.escape(status[bank])+'</p>')
    for x in rows:
        if x['bank']!=bank:continue
        parts.append('<article><a href="'+html.escape(x['url'],quote=True)+'">'+html.escape(x['title'])+'</a><p>'+html.escape(x['summary'])+'</p><small>'+x['date']+' | '+x['format']+' | '+html.escape(', '.join(x['pairs']) or 'Inget specifikt par identifierat')+'</small></article>')
    parts.append('</section>')
parts.append('<p>Inga resultat betyder att ingen aktuell källa verifierats, inte att banken saknar analyser.</p></html>')
(site/'index.html').write_text('\n'.join(parts),encoding='utf-8')
(site/'latest.json').write_text(json.dumps({'updated':NOW.isoformat(),'items':rows,'status':status},ensure_ascii=False,indent=2),encoding='utf-8')
manual=os.getenv('GITHUB_EVENT_NAME')=='workflow_dispatch'
if (manual or (NOW.weekday()<5 and NOW.hour==8)) and all(os.getenv(k) for k in ['SMTP_HOST','SMTP_USER','SMTP_PASSWORD','SMTP_FROM','REPORT_TO']):
    msg=EmailMessage();msg['From']=os.environ['SMTP_FROM'];msg['To']=os.environ['REPORT_TO'];msg['Subject']='Forex Bankmonitor v7 '+NOW.strftime('%Y-%m-%d')
    lines=['Aktuella verifierade FX-källor:','']
    for bank in SOURCES:
        lines.append(bank+': '+status[bank])
        for x in rows:
            if x['bank']==bank:lines.extend([x['date']+' '+x['title'],x['url']])
        lines.append('')
    msg.set_content('\n'.join(lines))
    with smtplib.SMTP(os.environ['SMTP_HOST'],int(os.getenv('SMTP_PORT','587')),timeout=30) as smtp:
        smtp.starttls();smtp.login(os.environ['SMTP_USER'],os.environ['SMTP_PASSWORD']);smtp.send_message(msg)
print('Direct source monitor:',len(rows),'articles',status)
