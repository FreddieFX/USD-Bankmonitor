"""Forex Bankmonitor v10: 12 FX pairs + DXY; hybrid discovery, no AI forecasts."""
import os,re,json,html,logging,smtplib,time
from io import BytesIO
from datetime import datetime,date,timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.parse import urlparse,urljoin
from email.message import EmailMessage
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from bs4 import BeautifulSoup
from pypdf import PdfReader

logging.basicConfig(level=logging.INFO,format='%(levelname)s %(message)s')
NOW=datetime.now(ZoneInfo('Europe/Stockholm'))
PAIRS=['EUR/USD','GBP/USD','USD/JPY','USD/CHF','USD/CAD','AUD/USD','NZD/USD','EUR/GBP','EUR/JPY','GBP/JPY','EUR/SEK','USD/SEK']
WATCH=PAIRS+['DXY']
MAX_AGE=int(os.getenv('MAX_ARTICLE_AGE_DAYS','90'))
DOMAINS={'ING':['think.ing.com'],'UBS':['ubs.com'],'Deutsche Bank':['dbresearch.com','dbresearch.de'],'SEB':['research.sebgroup.com','sebgroup.com']}
QUERIES={
'UBS':['site:ubs.com/global/en/wealthmanagement/insights/ forex currencies dollar outlook','site:ubs.com/global/en/wealthmanagement/insights/ USD EUR GBP JPY FX'],
'Deutsche Bank':['site:dbresearch.com foreign exchange FX dollar outlook','site:dbresearch.de currency forex EUR USD research'],
'SEB':['site:research.sebgroup.com/pdf/attachments/ Ögat valutaprognoser','site:sebgroup.com valuta prognos kronan FX Pilot']}
MONTH={'januari':1,'februari':2,'mars':3,'april':4,'maj':5,'juni':6,'juli':7,'augusti':8,'september':9,'oktober':10,'november':11,'december':12}
# Do not treat an incidental currency mention as proof of a real FX analysis.
TOPIC=re.compile(r'\b(?:FX|forex|foreign exchange|currency|currencies|exchange rate|exchange rates|dollar outlook|USD outlook|valuta\w*|kronan|kronkurs|växelkurs\w*|Ögat|FX Pilot)\b',re.I)
EXCLUDE=re.compile(r'\b(?:television|TV shows|watch episodes|movies|streaming|FX Networks|entertainment)\b',re.I)
SESSION=requests.Session()
SESSION.headers.update({'User-Agent':'Mozilla/5.0 (compatible; ForexBankmonitor/10)'})
SESSION.mount('https://',HTTPAdapter(max_retries=Retry(total=2,connect=2,read=2,backoff_factor=1,status_forcelist=[429,500,502,503,504])))
def host_ok(bank,url):
    p=urlparse(url);host=(p.hostname or '').lower()
    return p.scheme=='https' and any(host==d or host.endswith('.'+d) for d in DOMAINS[bank])
def fetch(url):
    try:
        r=SESSION.get(url,timeout=(12,30),stream=True);r.raise_for_status()
        parts=[];n=0
        for chunk in r.iter_content(65536):
            n+=len(chunk)
            if n>8_000_000:raise ValueError('file exceeds 8 MB')
            parts.append(chunk)
        r._content=b''.join(parts)
        return r,None
    except (requests.RequestException,ValueError) as e:return None,type(e).__name__+': '+str(e)[:100]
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
        pattern=r'\bDXY\b|DOLLAR INDEX' if p=='DXY' else r'(?<![A-Z])'+re.escape(p).replace('/',r'\s*/?\s*')+r'(?![A-Z])'
        if re.search(pattern,t):out.append(p)
    return out
def relevant(title,description):
    text=title+' '+description
    return bool((TOPIC.search(text) or pairs(text)) and not EXCLUDE.search(text))
def html_content(data):
    soup=BeautifulSoup(data[:900000],'html.parser')
    head=soup.select_one('h1') or soup.title
    title=head.get_text(' ',strip=True) if head else 'Bank research'
    meta=soup.select_one('meta[name="description"]') or soup.select_one('meta[property="og:description"]')
    summary=(meta.get('content','') if meta else '')[:450]
    vals=[]
    for selector,attr in [('meta[property="article:published_time"]','content'),('meta[name="date"]','content'),('meta[name="datePublished"]','content'),('time[datetime]','datetime')]:
        vals.extend(x.get(attr,'') for x in soup.select(selector))
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            obj=json.loads(script.get_text());nodes=obj if isinstance(obj,list) else [obj]
            for node in nodes:
                if isinstance(node,dict):vals.append(node.get('datePublished',''))
        except (ValueError,TypeError):pass
    published=next((d for v in vals if (d:=parse_date(v)) and recent(d)),None)
    return title,summary,soup.get_text(' ',strip=True)[:6000],published
def pdf_content(data):
    if not data.startswith(b'%PDF-'):return None,'PDF link returned non-PDF content'
    try:
        reader=PdfReader(BytesIO(data),strict=False)
        if reader.is_encrypted:return None,'encrypted PDF'
        texts=[p.extract_text() or '' for p in list(reader.pages)[:12]]
        if len(''.join(texts).strip())<100:return None,'PDF has no extractable text'
        first=' '.join(texts[:2])[:4500]
        dates=re.findall(r'\b\d{1,2}\s+(?:'+ '|'.join(MONTH)+r')[,\s]+20\d{2}\b',first,re.I)
        return (' '.join(texts),parse_date(dates[0]) if dates else None),None
    except Exception as e:return None,'PDF parse '+type(e).__name__
def verify(bank,url,hint=''):
    if not host_ok(bank,url):return None,'wrong publisher domain'
    r,error=fetch(url)
    if error:return None,error
    is_pdf=urlparse(url).path.lower().endswith('.pdf') or 'application/pdf' in r.headers.get('Content-Type','').lower()
    if is_pdf:
        parsed,error=pdf_content(r.content)
        if error:return None,error
        text,published=parsed;title=hint or bank+' PDF';summary=re.sub(r'\s+',' ',text[:450]);fmt='PDF'
    else:
        if 'html' not in r.headers.get('Content-Type','').lower():return None,'unsupported file type'
        title,summary,text,published=html_content(r.content);fmt='HTML'
    if not recent(published):return None,'no verified recent publication date'
    if not relevant(title,summary+' '+text[:1500]):return None,'not a focused FX publication'
    return {'bank':bank,'title':title,'url':url,'date':published.isoformat(),'summary':summary,'pairs':pairs(title+' '+summary+' '+text[:4000]),'format':fmt,'status':'verified'},None
def brave(bank):
    key=os.getenv('BRAVE_SEARCH_API_KEY')
    if not key:return [],['BRAVE_SEARCH_API_KEY missing']
    results=[];errors=[]
    for q in QUERIES[bank]:
        try:
            r=SESSION.get('https://api.search.brave.com/res/v1/web/search',headers={'X-Subscription-Token':key,'Accept':'application/json'},params={'q':q,'count':10,'freshness':'py'},timeout=25)
            r.raise_for_status()
            for x in r.json().get('web',{}).get('results',[]):
                url=x.get('url','');title=BeautifulSoup(x.get('title',''),'html.parser').get_text(' ',strip=True)
                snippet=BeautifulSoup(x.get('description',''),'html.parser').get_text(' ',strip=True)
                if host_ok(bank,url) and relevant(title,snippet):results.append({'url':url,'title':title,'snippet':snippet})
        except (requests.RequestException,ValueError,TypeError) as e:errors.append('Brave '+type(e).__name__)
    return results,errors
def candidates(bank):
    if bank!='ING':return brave(bank)
    index='https://think.ing.com/articles/'
    r,error=fetch(index)
    if error:return [],['ING index '+error]
    soup=BeautifulSoup(r.content,'html.parser');out=[]
    for a in soup.select('a[href]'):
        url=urljoin(index,a['href']).split('#')[0]
        if host_ok(bank,url) and any(p in urlparse(url).path for p in ['/articles/fx-daily-','/articles/fx-outlook-']):out.append({'url':url,'title':a.get_text(' ',strip=True),'snippet':''})
    return out,[]
verified=[];unverified=[];status={}
for bank in DOMAINS:
    hits,errors=candidates(bank);seen=set();v=0;u=0
    for hit in hits[:22]:
        url=hit['url']
        if url in seen:continue
        seen.add(url)
        item,reason=verify(bank,url,hit['title'])
        if item:verified.append(item);v+=1
        else:
            unverified.append({'bank':bank,'title':hit['title'],'url':url,'snippet':hit['snippet'][:400],'date':None,'reason':reason,'pairs':pairs(hit['title']+' '+hit['snippet']),'status':'unverified'})
            u+=1
            if reason:errors.append(reason)
    status[bank]=f'{v} verifierade, {u} ej verifierade; '+(', '.join(dict.fromkeys(errors)) if errors else 'OK')
    logging.info('%s: %s',bank,status[bank])
site=Path('site');site.mkdir(exist_ok=True)
css='body{font:16px system-ui;max-width:1000px;margin:auto;padding:24px;background:#f4f7fb;color:#1c2c45}section{background:white;border-radius:12px;padding:20px;margin:18px 0}article{padding:12px 0;border-top:1px solid #ddd}a{color:#0754a3}.warn{background:#fff3df;padding:12px;border-radius:8px}small{color:#555}'
parts=['<!doctype html><html lang="sv"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Forex Bankmonitor v10</title><style>'+css+'</style><h1>Forex Bankmonitor v10</h1><p>Bevakar '+html.escape(', '.join(WATCH))+'</p><p class="warn">Ej verifierade sökträffar är inte bankprognoser. AI-analys är inte aktiverad.</p>']
for bank in DOMAINS:
    parts.append('<section><h2>'+html.escape(bank)+'</h2><p>'+html.escape(status[bank])+'</p><h3>Verifierade analyser</h3>')
    matches=[x for x in verified if x['bank']==bank]
    if not matches:parts.append('<p>Inga aktuella analyser verifierade.</p>')
    for x in matches:
        parts.append('<article><a href="'+html.escape(x['url'],quote=True)+'">'+html.escape(x['title'])+'</a><p>'+html.escape(x['summary'])+'</p><small>'+x['date']+' | '+x['format']+' | '+html.escape(', '.join(x['pairs']) or 'Generell FX-analys')+'</small></article>')
    parts.append('<h3>Identifierade publikationer, ej verifierade</h3>')
    matches=[x for x in unverified if x['bank']==bank]
    if not matches:parts.append('<p>Inga ytterligare relevanta sökträffar.</p>')
    for x in matches:
        parts.append('<article><a href="'+html.escape(x['url'],quote=True)+'">'+html.escape(x['title'])+'</a><p>'+html.escape(x['snippet'])+'</p><small>Datum ej verifierat | '+html.escape(x['reason'] or 'okänt')+' | '+html.escape(', '.join(x['pairs']) or 'Generell FX-publikation')+'</small></article>')
    parts.append('</section>')
parts.append('</html>')
(site/'index.html').write_text('\n'.join(parts),encoding='utf-8')
(site/'latest.json').write_text(json.dumps({'updated':NOW.isoformat(),'watchlist':WATCH,'verified':verified,'discovered_unverified':unverified,'status':status},ensure_ascii=False,indent=2),encoding='utf-8')
manual=os.getenv('GITHUB_EVENT_NAME')=='workflow_dispatch'
if (manual or (NOW.weekday()<5 and NOW.hour==8)) and all(os.getenv(k) for k in ['SMTP_HOST','SMTP_USER','SMTP_PASSWORD','SMTP_FROM','REPORT_TO']):
    msg=EmailMessage();msg['From']=os.environ['SMTP_FROM'];msg['To']=os.environ['REPORT_TO'];msg['Subject']='Forex Bankmonitor v10 '+NOW.strftime('%Y-%m-%d')
    lines=['12 valutapar + DXY: '+', '.join(WATCH),'','VERIFIERADE ANALYSER:']
    for x in verified:lines.extend([x['bank']+' | '+x['date']+' | '+x['title'],x['url']])
    lines.extend(['','EJ VERIFIERADE PUBLIKATIONER (INTE BANKPROGNOSER):'])
    for x in unverified:lines.extend([x['bank']+' | '+x['title']+' | datum ej verifierat | '+str(x['reason']),x['url']])
    msg.set_content('\n'.join(lines))
    with smtplib.SMTP(os.environ['SMTP_HOST'],int(os.getenv('SMTP_PORT','587')),timeout=30) as smtp:
        smtp.starttls();smtp.login(os.environ['SMTP_USER'],os.environ['SMTP_PASSWORD']);smtp.send_message(msg)
print('Hybrid v10:',len(verified),'verified;',len(unverified),'unverified;',status)
