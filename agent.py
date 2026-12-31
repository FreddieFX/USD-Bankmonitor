"""Forex Bankmonitor v8: ING direct + Brave Search discovery + PDF parsing.
Search snippets are discovery only, never bank forecasts.
"""
import os,re,json,html,logging,smtplib
from io import BytesIO
from pathlib import Path
from datetime import datetime,timedelta,date
from zoneinfo import ZoneInfo
from urllib.parse import urlparse,urljoin
from email.message import EmailMessage
import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader

logging.basicConfig(level=logging.INFO,format='%(levelname)s %(message)s')
NOW=datetime.now(ZoneInfo('Europe/Stockholm'))
MAX_DAYS=int(os.getenv('MAX_ARTICLE_AGE_DAYS','90'))
C=['EUR','GBP','AUD','NZD','USD','CAD','CHF','JPY']
WATCH=[a+'/'+b for i,a in enumerate(C) for b in C[i+1:]]+['USD/SEK','EUR/SEK','DXY']
DOMAINS={'ING':['think.ing.com'],'UBS':['ubs.com'],'Deutsche Bank':['dbresearch.com','dbresearch.de'],'SEB':['research.sebgroup.com']}
INDEX='https://think.ing.com/articles/'
QUERIES={
 'UBS':'site:ubs.com/global/en/wealthmanagement/insights/ (forex OR currencies OR dollar) outlook',
 'Deutsche Bank':'site:dbresearch.com/PROD/IE-PROD/ (FX OR currency OR dollar) outlook',
 'SEB':'site:research.sebgroup.com/pdf/attachments/ Ögat valutaprognoser filetype:pdf'}
BACKUP={
 'UBS':['https://www.ubs.com/global/en/wealthmanagement/insights/marketnews/article.4025276.html'],
 'Deutsche Bank':['https://www.dbresearch.com/PROD/IE-PROD/PROD0000000000659913.xhtml'],
 'SEB':['https://research.sebgroup.com/pdf/attachments/6Co6qY1vZE0bakd6WJG7y8JILZmq4q0LTugyyvVIIREB.pdf']}
MONTH={'januari':1,'februari':2,'mars':3,'april':4,'maj':5,'juni':6,'juli':7,'augusti':8,'september':9,'oktober':10,'november':11,'december':12}
FX=re.compile(r'\b(?:FX|forex|foreign exchange|currenc(?:y|ies)|dollar|USD|EUR|JPY|valuta\w*|kron\w*|sterling)\b',re.I)
SESSION=requests.Session();SESSION.headers.update({'User-Agent':'Mozilla/5.0 (compatible; ForexBankmonitor/8)'})
def host_ok(bank,url):
    p=urlparse(url);host=(p.hostname or '').lower()
    return p.scheme=='https' and any(host==d or host.endswith('.'+d) for d in DOMAINS[bank])
def fetch(url):
    try:
        r=SESSION.get(url,timeout=20,stream=True);r.raise_for_status()
        parts=[];n=0
        for part in r.iter_content(65536):
            n+=len(part)
            if n>8_000_000:raise ValueError('file exceeds 8MB limit')
            parts.append(part)
        r._content=b''.join(parts)
        return r,None
    except (requests.RequestException,ValueError) as e:return None,type(e).__name__+': '+str(e)[:75]
def recent(d):
    return d and NOW.date()-timedelta(days=MAX_DAYS)<=d<=NOW.date()
def parse_date(raw):
    if not raw:return None
    raw=str(raw).strip()
    try:return datetime.fromisoformat(raw.replace('Z','+00:00')).date()
    except ValueError:pass
    m=re.search(r'\b(\d{1,2})\s+('+ '|'.join(MONTH)+r')[,\s]+(20\d{2})\b',raw,re.I)
    if m:
        try:return date(int(m[3]),MONTH[m[2].lower()],int(m[1]))
        except ValueError:pass
    return None
def pairs(text):
    t=text.upper();out=[]
    for p in WATCH:
        pat=r'\bDXY\b|DOLLAR INDEX' if p=='DXY' else r'(?<![A-Z])'+re.escape(p).replace('/',r'\s*/?\s*')+r'(?![A-Z])'
        if re.search(pat,t):out.append(p)
    return out
def pdf_data(data):
    if not data.startswith(b'%PDF-'):return None,'not a PDF (HTML or access page returned)'
    try:
        reader=PdfReader(BytesIO(data),strict=False)
        if reader.is_encrypted:return None,'encrypted PDF'
        texts=[p.extract_text() or '' for p in list(reader.pages)[:12]]
        if len(''.join(texts).strip())<100:return None,'PDF text missing; OCR needed'
        head=' '.join(texts[:2])[:5000]
        candidates=re.findall(r'\b\d{1,2}\s+(?:'+ '|'.join(MONTH)+r')[,\s]+20\d{2}\b',head,re.I)
        # A report may contain several dates: use first issue date, not a future forecast date.
        published=parse_date(candidates[0]) if candidates else None
        return (' '.join(texts),published),None
    except Exception as e:return None,'PDF parsing '+type(e).__name__
def html_data(data):
    soup=BeautifulSoup(data[:900000],'html.parser')
    heading=soup.select_one('h1') or soup.title
    title=heading.get_text(' ',strip=True) if heading else 'FX research'
    meta=soup.select_one('meta[name="description"]') or soup.select_one('meta[property="og:description"]')
    desc=(meta.get('content','') if meta else '')[:350]
    vals=[]
    for sel,attr in [('meta[property="article:published_time"]','content'),('meta[name="date"]','content'),('meta[name="datePublished"]','content'),('time[datetime]','datetime')]:
        vals.extend(t.get(attr,'') for t in soup.select(sel))
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            obj=json.loads(script.get_text());stack=obj if isinstance(obj,list) else [obj]
            for node in stack:
                if isinstance(node,dict):vals.append(node.get('datePublished',''))
        except (ValueError,TypeError):pass
    dates=[parse_date(v) for v in vals]
    return title,desc,soup.get_text(' ',strip=True)[:6000],next((d for d in dates if recent(d)),None)
def validate(bank,url,discovery_title=''):
    if not host_ok(bank,url):return None,'rejected domain'
    r,error=fetch(url)
    if error:return None,error
    pdf=urlparse(url).path.lower().endswith('.pdf') or 'application/pdf' in r.headers.get('Content-Type','').lower()
    if pdf:
        parsed,error=pdf_data(r.content)
        if error:return None,error
        text,published=parsed
        title=discovery_title or ('Ögat - SEB' if bank=='SEB' else bank+' PDF')
        summary=re.sub(r'\s+',' ',text[:350]);format_='PDF'
    else:
        if 'html' not in r.headers.get('Content-Type','').lower():return None,'unsupported response type'
        title,summary,text,published=html_data(r.content);format_='HTML'
    if not recent(published):return None,'missing or outdated publication date'
    if not FX.search(title+' '+summary+' '+text[:4000]):return None,'not FX-related'
    return {'bank':bank,'title':title,'url':url,'date':published.isoformat(),'summary':summary,'pairs':pairs(title+' '+summary+' '+text[:4000]),'format':format_},None
def brave(bank):
    key=os.getenv('BRAVE_SEARCH_API_KEY')
    if not key:return [],'BRAVE_SEARCH_API_KEY not configured'
    try:
        response=SESSION.get('https://api.search.brave.com/res/v1/web/search',headers={'X-Subscription-Token':key,'Accept':'application/json'},params={'q':QUERIES[bank],'count':10,'freshness':'pm'},timeout=25)
        response.raise_for_status()
        results=response.json().get('web',{}).get('results',[])
        return [(x.get('url',''),x.get('title','')) for x in results if host_ok(bank,x.get('url',''))],None
    except (requests.RequestException,ValueError,TypeError) as e:return [],'Search API: '+type(e).__name__
def discover(bank):
    candidate=[];notes=[]
    if bank=='ING':
        r,error=fetch(INDEX)
        if error:notes.append('ING index: '+error)
        else:
            soup=BeautifulSoup(r.content,'html.parser')
            for a in soup.select('a[href]'):
                link=urljoin(INDEX,a['href']).split('#')[0]
                if host_ok(bank,link) and any(t in urlparse(link).path for t in ['/articles/fx-daily-','/articles/fx-outlook-']):candidate.append((link,a.get_text(' ',strip=True)))
    else:
        candidate,error=brave(bank)
        if error:notes.append(error)
        candidate += [(url,'') for url in BACKUP.get(bank,[])]
    rows=[];seen=set()
    for url,title in candidate[:18]:
        if url in seen:continue
        seen.add(url)
        item,error=validate(bank,url,title)
        if item:rows.append(item)
        elif error:notes.append(error)
    return rows,f'{len(rows)} verifierade artiklar; '+(', '.join(dict.fromkeys(notes)) if notes else 'OK')
rows=[];status={}
for bank in DOMAINS:
    found,state=discover(bank);rows.extend(found);status[bank]=state
    logging.info('%s: %s',bank,state)
site=Path('site');site.mkdir(exist_ok=True)
parts=['<!doctype html><html lang="sv"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Forex Bankmonitor v8</title><style>body{font:16px system-ui;max-width:900px;margin:auto;padding:22px;background:#f5f7fa}section{background:white;border-radius:12px;padding:20px;margin:14px 0}article{border-top:1px solid #ddd;padding:12px 0}</style><h1>Forex Bankmonitor v8</h1><p>28 G8-par, USD/SEK, EUR/SEK och DXY. Endast verifierade och daterade bankkällor.</p>']
for bank in DOMAINS:
    parts.append('<section><h2>'+html.escape(bank)+'</h2><p>'+html.escape(status[bank])+'</p>')
    for item in rows:
        if item['bank']!=bank:continue
        parts.append('<article><a href="'+html.escape(item['url'],quote=True)+'">'+html.escape(item['title'])+'</a><p>'+html.escape(item['summary'])+'</p><small>'+item['date']+' | '+item['format']+' | '+html.escape(', '.join(item['pairs']) or 'Inget specifikt par identifierat')+'</small></article>')
    parts.append('</section>')
parts.append('<p>Tomt avsnitt betyder att ingen aktuell artikel verifierades. Sökträffar är inte bankprognoser.</p></html>')
(site/'index.html').write_text('\n'.join(parts),encoding='utf-8')
(site/'latest.json').write_text(json.dumps({'updated':NOW.isoformat(),'items':rows,'status':status},ensure_ascii=False,indent=2),encoding='utf-8')
manual=os.getenv('GITHUB_EVENT_NAME')=='workflow_dispatch'
if (manual or (NOW.weekday()<5 and NOW.hour==8)) and all(os.getenv(k) for k in ['SMTP_HOST','SMTP_USER','SMTP_PASSWORD','SMTP_FROM','REPORT_TO']):
    msg=EmailMessage();msg['From']=os.environ['SMTP_FROM'];msg['To']=os.environ['REPORT_TO'];msg['Subject']='Forex Bankmonitor v8 '+NOW.strftime('%Y-%m-%d')
    lines=['Verifierade FX-artiklar från bankernas egna webbplatser.','']
    for bank in DOMAINS:
        lines.append(bank+': '+status[bank])
        for item in rows:
            if item['bank']==bank:lines.extend([item['date']+' '+item['title'],item['url']])
        lines.append('')
    msg.set_content('\n'.join(lines))
    with smtplib.SMTP(os.environ['SMTP_HOST'],int(os.getenv('SMTP_PORT','587')),timeout=30) as smtp:
        smtp.starttls();smtp.login(os.environ['SMTP_USER'],os.environ['SMTP_PASSWORD']);smtp.send_message(msg)
print('Hybrid source monitor:',len(rows),'articles',status)
