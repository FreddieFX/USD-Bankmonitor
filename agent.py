"""Forex Bankmonitor v9: verified articles separate from unverified Brave discoveries."""
import os,re,json,html,logging,smtplib
from io import BytesIO
from datetime import datetime,date,timedelta
from zoneinfo import ZoneInfo
from urllib.parse import urlparse,urljoin
from pathlib import Path
from email.message import EmailMessage
import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader
logging.basicConfig(level=logging.INFO,format='%(levelname)s %(message)s')
NOW=datetime.now(ZoneInfo('Europe/Stockholm'))
MAX_AGE=int(os.getenv('MAX_ARTICLE_AGE_DAYS','90'))
C=['EUR','GBP','AUD','NZD','USD','CAD','CHF','JPY']
WATCH=[a+'/'+b for i,a in enumerate(C) for b in C[i+1:]]+['USD/SEK','EUR/SEK','DXY']
DOMAINS={'ING':['think.ing.com'],'UBS':['ubs.com'],'Deutsche Bank':['dbresearch.com','dbresearch.de'],'SEB':['research.sebgroup.com']}
QUERIES={'UBS':'site:ubs.com/global/en/wealthmanagement/insights/ (currency OR forex OR dollar) outlook','Deutsche Bank':'site:dbresearch.com/PROD/IE-PROD/ (FX OR currency OR dollar) research','SEB':'site:research.sebgroup.com/pdf/attachments/ Ögat valuta filetype:pdf'}
MONTH={'januari':1,'februari':2,'mars':3,'april':4,'maj':5,'juni':6,'juli':7,'augusti':8,'september':9,'oktober':10,'november':11,'december':12}
FX=re.compile(r'\b(?:FX|forex|foreign exchange|currenc(?:y|ies)|dollar|USD|EUR|JPY|valuta\w*|kron\w*|sterling)\b',re.I)
SESSION=requests.Session();SESSION.headers.update({'User-Agent':'Mozilla/5.0 (compatible; ForexBankmonitor/9)'})
def host_ok(bank,url):
    p=urlparse(url);h=(p.hostname or '').lower()
    return p.scheme=='https' and any(h==d or h.endswith('.'+d) for d in DOMAINS[bank])
def fetch(url):
    try:
        r=SESSION.get(url,timeout=18,stream=True);r.raise_for_status()
        chunks=[];size=0
        for chunk in r.iter_content(65536):
            size+=len(chunk)
            if size>8_000_000:raise ValueError('file too large')
            chunks.append(chunk)
        r._content=b''.join(chunks)
        return r,None
    except (requests.RequestException,ValueError) as e:return None,type(e).__name__+': '+str(e)[:80]
def parse_date(raw):
    if not raw:return None
    try:return datetime.fromisoformat(str(raw).strip().replace('Z','+00:00')).date()
    except ValueError:pass
    m=re.search(r'\b(\d{1,2})\s+('+ '|'.join(MONTH)+r')[,\s]+(20\d{2})\b',str(raw),re.I)
    if m:
        try:return date(int(m[3]),MONTH[m[2].lower()],int(m[1]))
        except ValueError:pass
    return None
def recent(d):return d is not None and NOW.date()-timedelta(days=MAX_AGE)<=d<=NOW.date()
def pairs(text):
    t=text.upper();out=[]
    for p in WATCH:
        pat=r'\bDXY\b|DOLLAR INDEX' if p=='DXY' else r'(?<![A-Z])'+re.escape(p).replace('/',r'\s*/?\s*')+r'(?![A-Z])'
        if re.search(pat,t):out.append(p)
    return out
def pdf_extract(data):
    if not data.startswith(b'%PDF-'):return None,'PDF URL returned non-PDF content'
    try:
        reader=PdfReader(BytesIO(data),strict=False)
        if reader.is_encrypted:return None,'encrypted PDF'
        pages=[p.extract_text() or '' for p in list(reader.pages)[:12]]
        if len(''.join(pages).strip())<100:return None,'no extractable PDF text (OCR needed)'
        text=' '.join(pages)
        dates=re.findall(r'\b\d{1,2}\s+(?:'+ '|'.join(MONTH)+r')[,\s]+20\d{2}\b',' '.join(pages[:2])[:4500],re.I)
        # The first printed issue date is treated as publication date.
        return (text,parse_date(dates[0]) if dates else None),None
    except Exception as e:return None,'PDF parse '+type(e).__name__
def html_extract(data):
    soup=BeautifulSoup(data[:900000],'html.parser')
    heading=soup.select_one('h1') or soup.title
    title=heading.get_text(' ',strip=True) if heading else 'FX research'
    desc=soup.select_one('meta[name="description"]') or soup.select_one('meta[property="og:description"]')
    summary=(desc.get('content','') if desc else '')[:350]
    vals=[]
    for sel,attr in [('meta[property="article:published_time"]','content'),('meta[name="date"]','content'),('meta[name="datePublished"]','content'),('time[datetime]','datetime')]:
        vals.extend(tag.get(attr,'') for tag in soup.select(sel))
    for tag in soup.select('script[type="application/ld+json"]'):
        try:
            obj=json.loads(tag.get_text());nodes=obj if isinstance(obj,list) else [obj]
            for node in nodes:
                if isinstance(node,dict):vals.append(node.get('datePublished',''))
        except (ValueError,TypeError):pass
    published=next((d for v in vals if (d:=parse_date(v)) and recent(d)),None)
    return title,summary,soup.get_text(' ',strip=True)[:6000],published
def verify(bank,url,title_hint=''):
    if not host_ok(bank,url):return None,'publisher domain mismatch'
    r,error=fetch(url)
    if error:return None,error
    is_pdf=urlparse(url).path.lower().endswith('.pdf') or 'application/pdf' in r.headers.get('Content-Type','').lower()
    if is_pdf:
        parsed,error=pdf_extract(r.content)
        if error:return None,error
        text,published=parsed;title=title_hint or bank+' PDF';summary=re.sub(r'\s+',' ',text[:350]);fmt='PDF'
    else:
        if 'html' not in r.headers.get('Content-Type','').lower():return None,'unsupported response format'
        title,summary,text,published=html_extract(r.content);fmt='HTML'
    if not recent(published):return None,'publication date not verified within 90 days'
    if not FX.search(title+' '+summary+' '+text[:4000]):return None,'not FX related'
    return {'bank':bank,'title':title,'url':url,'date':published.isoformat(),'summary':summary,'pairs':pairs(title+' '+summary+' '+text[:4000]),'format':fmt,'status':'verified'},None
def brave(bank):
    key=os.getenv('BRAVE_SEARCH_API_KEY')
    if not key:return [],'BRAVE_SEARCH_API_KEY missing'
    try:
        r=SESSION.get('https://api.search.brave.com/res/v1/web/search',headers={'X-Subscription-Token':key,'Accept':'application/json'},params={'q':QUERIES[bank],'count':10,'freshness':'pm'},timeout=25)
        r.raise_for_status()
        items=r.json().get('web',{}).get('results',[])
        return [{'url':x.get('url',''),'title':re.sub('<[^>]+>','',x.get('title','')),'snippet':re.sub('<[^>]+>','',x.get('description',''))} for x in items if host_ok(bank,x.get('url',''))],None
    except (requests.RequestException,ValueError,TypeError) as e:return [],'Brave API '+type(e).__name__
def candidates(bank):
    if bank!='ING':return brave(bank)
    url='https://think.ing.com/articles/'
    r,error=fetch(url)
    if error:return [],'ING index '+error
    soup=BeautifulSoup(r.content,'html.parser');out=[]
    for a in soup.select('a[href]'):
        link=urljoin(url,a['href']).split('#')[0]
        if host_ok(bank,link) and any(p in urlparse(link).path for p in ['/articles/fx-daily-','/articles/fx-outlook-']):out.append({'url':link,'title':a.get_text(' ',strip=True),'snippet':''})
    return out,None
verified=[];discovered=[];status={}
for bank in DOMAINS:
    hits,error=candidates(bank)
    problems=[error] if error else []
    seen=set();ok=0;unverified=0
    for hit in hits[:14]:
        url=hit['url']
        if url in seen:continue
        seen.add(url)
        item,reason=verify(bank,url,hit['title'])
        if item:verified.append(item);ok+=1
        else:
            # No date claim based on search ranking or snippet. Link provenance = bank domain only.
            discovered.append({'bank':bank,'title':hit['title'] or 'Bankpublikation','url':url,'snippet':hit['snippet'][:350],'date':None,'reason':reason,'pairs':pairs(hit['title']+' '+hit['snippet']),'status':'unverified'})
            unverified+=1
            if reason:problems.append(reason)
    status[bank]=f'{ok} verifierade, {unverified} sökträffar ej verifierade; '+(', '.join(dict.fromkeys(problems)) if problems else 'OK')
    logging.info('%s: %s',bank,status[bank])
site=Path('site');site.mkdir(exist_ok=True)
parts=['<!doctype html><html lang="sv"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Forex Bankmonitor v9</title><style>body{font:16px system-ui;max-width:1000px;margin:auto;padding:24px;background:#f5f7fa;color:#1c2c45}section{background:white;padding:20px;margin:16px 0;border-radius:12px}article{padding:12px 0;border-top:1px solid #ddd}small{color:#555}.warning{background:#fff3df;padding:12px;border-radius:8px}a{color:#0754a3}</style><h1>Forex Bankmonitor v9</h1><p>28 G8-korsningar, USD/SEK, EUR/SEK och DXY.</p><p class="warning">Sökträffar är inte verifierade analyser och ska inte användas som bankprognoser.</p>']
for bank in DOMAINS:
    parts.append('<section><h2>'+html.escape(bank)+'</h2><p>'+html.escape(status[bank])+'</p><h3>Verifierade FX-analyser</h3>')
    subset=[x for x in verified if x['bank']==bank]
    if not subset:parts.append('<p>Inga aktuella analyser kunde verifieras.</p>')
    for x in subset:
        parts.append('<article><a href="'+html.escape(x['url'],quote=True)+'">'+html.escape(x['title'])+'</a><p>'+html.escape(x['summary'])+'</p><small>'+x['date']+' | '+x['format']+' | '+html.escape(', '.join(x['pairs']) or 'Inget specifikt valutapar')+'</small></article>')
    parts.append('<h3>Identifierade publikationer, ej verifierade</h3>')
    subset=[x for x in discovered if x['bank']==bank]
    if not subset:parts.append('<p>Inga ytterligare sökträffar.</p>')
    for x in subset:
        parts.append('<article><a href="'+html.escape(x['url'],quote=True)+'">'+html.escape(x['title'])+'</a><p>'+html.escape(x['snippet'])+'</p><small>Datum: ej verifierat | Orsak: '+html.escape(x['reason'] or 'okänd')+' | '+html.escape(', '.join(x['pairs']) or 'Inget specifikt valutapar')+'</small></article>')
    parts.append('</section>')
parts.append('</html>')
(site/'index.html').write_text('\n'.join(parts),encoding='utf-8')
(site/'latest.json').write_text(json.dumps({'updated':NOW.isoformat(),'verified':verified,'discovered_unverified':discovered,'status':status},ensure_ascii=False,indent=2),encoding='utf-8')
manual=os.getenv('GITHUB_EVENT_NAME')=='workflow_dispatch'
if (manual or (NOW.weekday()<5 and NOW.hour==8)) and all(os.getenv(k) for k in ['SMTP_HOST','SMTP_USER','SMTP_PASSWORD','SMTP_FROM','REPORT_TO']):
    msg=EmailMessage();msg['From']=os.environ['SMTP_FROM'];msg['To']=os.environ['REPORT_TO'];msg['Subject']='Forex Bankmonitor v9 '+NOW.strftime('%Y-%m-%d')
    lines=['VERIFIERADE FX-ANALYSER:']
    for x in verified:lines.extend([x['bank']+' | '+x['date']+' | '+x['title'],x['url']])
    lines.extend(['','IDENTIFIERADE PUBLIKATIONER (EJ VERIFIERADE, INGA BANKPROGNOSER):'])
    for x in discovered:lines.extend([x['bank']+' | '+x['title']+' | datum ej verifierat | '+str(x['reason']),x['url']])
    msg.set_content('\n'.join(lines))
    with smtplib.SMTP(os.environ['SMTP_HOST'],int(os.getenv('SMTP_PORT','587')),timeout=30) as smtp:
        smtp.starttls();smtp.login(os.environ['SMTP_USER'],os.environ['SMTP_PASSWORD']);smtp.send_message(msg)
print('Hybrid v9:',len(verified),'verified;',len(discovered),'unverified;',status)
