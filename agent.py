"""Forex Bankmonitor v14: 3/10/30-day freshness; verified and unverified separate."""
import os,re,json,html,logging,smtplib
from io import BytesIO
from pathlib import Path
from datetime import datetime,date,timedelta
from zoneinfo import ZoneInfo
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
LIMITS={'Daglig':3,'Veckovis':10,'Långsiktig':30}
DOMAINS={'ING':['think.ing.com'],'UBS':['ubs.com'],'Deutsche Bank':['dbresearch.com','dbresearch.de'],'SEB':['research.sebgroup.com','sebgroup.com'],'OCBC Bank':['ocbc.com'],'ActionForex':['actionforex.com'],'FXStreet':['fxstreet.com']}
QUERIES={'UBS':['site:ubs.com/global/en/wealthmanagement/insights/ forex currency daily','site:ubs.com/global/en/wealthmanagement/insights/ currency outlook'],
'Deutsche Bank':['site:dbresearch.com foreign exchange FX dollar outlook','site:dbresearch.de forex currency research','site:dbresearch.com SEK krona EUR/SEK USD/SEK outlook'],
'SEB':['site:research.sebgroup.com/pdf/attachments/ Ögat valuta','site:sebgroup.com FX Pilot valutaprognos','site:sebgroup.com EUR/SEK USD/SEK krona outlook'],
'OCBC Bank':['site:ocbc.com/group/research/ FX daily market outlook','site:ocbc.com/group/research/ FX weekly USD','site:ocbc.com/group/research/ DXY dollar index'],
'ActionForex':['site:actionforex.com/technical-outlook/ EUR/USD Daily Outlook','site:actionforex.com/technical-outlook/ USD/JPY GBP/USD daily outlook','site:actionforex.com/contributors/technical-analysis/ NZD/USD outlook'],
'FXStreet':['site:fxstreet.com/analysis/ EUR/USD USD/JPY forex outlook','site:fxstreet.com/analysis/ dollar DXY currency analysis','site:fxstreet.com/analysis/ DXY US Dollar Index outlook']}
MONTH={'januari':1,'februari':2,'mars':3,'april':4,'maj':5,'juni':6,'juli':7,'augusti':8,'september':9,'oktober':10,'november':11,'december':12}
FX=re.compile(r'\b(?:FX|forex|foreign exchange|currency|currencies|exchange rate|exchange rates|valuta\w*|kronan|växelkurs\w*|dollar outlook|Ögat|FX Pilot)\b',re.I)
EXCLUDE=re.compile(r'\b(?:FX Networks|TV shows|watch episodes|streaming|movies|television)\b',re.I)
SESSION=requests.Session();SESSION.headers.update({'User-Agent':'Mozilla/5.0 (compatible; ForexBankmonitor/14)'})
SESSION.mount('https://',HTTPAdapter(max_retries=Retry(total=2,connect=2,read=2,backoff_factor=1,status_forcelist=[429,500,502,503,504])))
def host_ok(bank,url):
    p=urlparse(url);h=(p.hostname or '').lower()
    return p.scheme=='https' and any(h==d or h.endswith('.'+d) for d in DOMAINS[bank])
def fetch(url):
    try:
        r=SESSION.get(url,timeout=(12,30),stream=True);r.raise_for_status()
        chunks=[];size=0
        for chunk in r.iter_content(65536):
            size+=len(chunk)
            if size>10_000_000:raise ValueError('document over 10 MB')
            chunks.append(chunk)
        r._content=b''.join(chunks)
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
def pairs(text):
    t=text.upper();out=[]
    for p in WATCH:
        pat=r'\bDXY\b|DOLLAR INDEX' if p=='DXY' else r'(?<![A-Z])'+re.escape(p).replace('/',r'\s*/?\s*')+r'(?![A-Z])'
        if re.search(pat,t):out.append(p)
    return out
def fx_related(title,summary):
    t=title+' '+summary
    return bool((FX.search(t) or pairs(t)) and not EXCLUDE.search(t))
def classify(title,summary):
    t=(title+' '+summary).lower()
    if re.search(r'\b(?:daily|daglig|today|today.s|morning|intraday)\b',t):return 'Daglig'
    if re.search(r'\b(?:weekly|week ahead|veckovis|veckobrev|this week|ö gat|ögat)\b',t):return 'Veckovis'
    return 'Långsiktig'
def html_read(data):
    soup=BeautifulSoup(data[:900000],'html.parser')
    h=soup.select_one('h1') or soup.title
    title=h.get_text(' ',strip=True) if h else 'FX research'
    meta=soup.select_one('meta[name="description"]') or soup.select_one('meta[property="og:description"]')
    summary=(meta.get('content','') if meta else '')[:400]
    vals=[]
    for sel,attr in [('meta[property="article:published_time"]','content'),('meta[name="date"]','content'),('meta[name="datePublished"]','content'),('time[datetime]','datetime')]:
        vals.extend(t.get(attr,'') for t in soup.select(sel))
    for tag in soup.select('script[type="application/ld+json"]'):
        try:
            obj=json.loads(tag.get_text());nodes=obj if isinstance(obj,list) else [obj]
            for node in nodes:
                if isinstance(node,dict):vals.append(node.get('datePublished',''))
        except (ValueError,TypeError):pass
    dates=[parse_date(v) for v in vals]
    # Do not replace publication date with last indexed/modified date.
    published=next((d for d in dates if d and d<=NOW.date()),None)
    return title,summary,soup.get_text(' ',strip=True)[:6000],published
def pdf_read(data):
    if not data.startswith(b'%PDF-'):return None,'PDF link did not return a PDF'
    try:
        reader=PdfReader(BytesIO(data),strict=False)
        if reader.is_encrypted:return None,'encrypted PDF'
        pages=[p.extract_text() or '' for p in list(reader.pages)[:12]]
        if len(''.join(pages).strip())<100:return None,'PDF text unavailable'
        first=' '.join(pages[:2])[:4500]
        matches=re.findall(r'\b\d{1,2}\s+(?:'+ '|'.join(MONTH)+r')[,\s]+20\d{2}\b',first,re.I)
        return (' '.join(pages),parse_date(matches[0]) if matches else None),None
    except Exception as e:return None,'PDF error '+type(e).__name__
def verify(bank,url,hint=''):
    if not host_ok(bank,url):return None,'wrong publisher domain'
    r,error=fetch(url)
    if error:return None,error
    pdf=urlparse(url).path.lower().endswith('.pdf') or 'application/pdf' in r.headers.get('Content-Type','').lower()
    if pdf:
        parsed,error=pdf_read(r.content)
        if error:return None,error
        text,published=parsed;title=hint or bank+' PDF';summary=re.sub(r'\s+',' ',text[:400]);fmt='PDF'
    else:
        if 'html' not in r.headers.get('Content-Type','').lower():return None,'unsupported response format'
        title,summary,text,published=html_read(r.content);fmt='HTML'
    if not published:return None,'publication date not verified'
    if not fx_related(title,summary+' '+text[:1200]):return None,'not FX-related'
    category=classify(title,summary)
    age=(NOW.date()-published).days
    item={'bank':bank,'title':title,'url':url,'date':published.isoformat(),'age_days':age,'category':category,'summary':summary,'pairs':pairs(title) or pairs(title+' '+summary),'format':fmt,'status':'verified'}
    item['source_type']='Bankanalys' if bank in ('ING','UBS','Deutsche Bank','SEB','OCBC Bank') else 'Oberoende marknads-/teknisk analys'
    return item,None
def brave(bank):
    key=os.getenv('BRAVE_SEARCH_API_KEY')
    if not key:return [],['BRAVE_SEARCH_API_KEY missing']
    found=[];errors=[]
    for query in QUERIES.get(bank,[]):
        try:
            r=SESSION.get('https://api.search.brave.com/res/v1/web/search',headers={'X-Subscription-Token':key,'Accept':'application/json'},params={'q':query,'count':10,'freshness':'pm'},timeout=25)
            r.raise_for_status()
            for x in r.json().get('web',{}).get('results',[]):
                url=x.get('url','');title=BeautifulSoup(x.get('title',''),'html.parser').get_text(' ',strip=True)
                snippet=BeautifulSoup(x.get('description',''),'html.parser').get_text(' ',strip=True)
                if host_ok(bank,url) and fx_related(title,snippet):found.append({'url':url,'title':title,'snippet':snippet})
        except (requests.RequestException,ValueError,TypeError) as e:errors.append('Brave '+type(e).__name__)
    return found,errors
def discover(bank):
    if bank=='ActionForex':
        # Direct category listing; each link is checked against the article itself.
        index='https://www.actionforex.com/category/technical-outlook/'
        r,error=fetch(index)
        if error:
            fallback,issues=brave(bank)
            return fallback,['ActionForex index '+error]+issues
        soup=BeautifulSoup(r.content,'html.parser');hits=[]
        for a in soup.select('a[href]'):
            url=urljoin(index,a['href']).split('#')[0]
            title=a.get_text(' ',strip=True)
            if (host_ok(bank,url) and '/technical-outlook/' in urlparse(url).path
                and re.search(r'/\d+-',urlparse(url).path) and pairs(title)):
                hits.append({'url':url,'title':title,'snippet':''})
        # Deduplicate before limiting; no search-index dates used.
        return list({x['url']:x for x in hits}.values())[:100],[]
    if bank!='ING':return brave(bank)
    index='https://think.ing.com/market/fx/'
    r,error=fetch(index)
    if error:return [],['ING index '+error]
    soup=BeautifulSoup(r.content,'html.parser');hits=[]
    for a in soup.select('a[href]'):
        url=urljoin(index,a['href']).split('#')[0]
        if host_ok(bank,url) and ('/articles/' in urlparse(url).path) and (fx_related(a.get_text(' ',strip=True),'') or 'fx-' in urlparse(url).path):
            hits.append({'url':url,'title':a.get_text(' ',strip=True),'snippet':''})
    return hits,[]
def targeted(bank):
    if bank not in ('ActionForex','ING','SEB','FXStreet'):return [],[]
    key=os.getenv('BRAVE_SEARCH_API_KEY')
    if not key:return [],['targeted search skipped: no API key']
    searches={
      'ActionForex':['site:actionforex.com/contributors/technical-analysis/ "NZD/USD"'],
      'ING':['site:think.ing.com/articles/ "EUR/SEK" "USD/SEK"','site:think.ing.com/articles/ "DXY"'],
      'SEB':['site:sebgroup.com "EUR/SEK" "USD/SEK" valuta'],
      'FXStreet':['site:fxstreet.com/analysis/ "DXY" "US Dollar Index"']}
    found=[];issues=[]
    for q in searches[bank]:
        try:
            r=SESSION.get('https://api.search.brave.com/res/v1/web/search',
               headers={'X-Subscription-Token':key,'Accept':'application/json'},
               params={'q':q,'count':10,'freshness':'pm'},timeout=25)
            r.raise_for_status()
            for hit in r.json().get('web',{}).get('results',[]):
                url=hit.get('url','');title=BeautifulSoup(hit.get('title',''),'html.parser').get_text(' ',strip=True)
                snippet=BeautifulSoup(hit.get('description',''),'html.parser').get_text(' ',strip=True)
                if host_ok(bank,url) and fx_related(title,snippet):
                    found.append({'url':url,'title':title,'snippet':snippet})
        except (requests.RequestException,ValueError,TypeError) as exc:
            issues.append('targeted Brave '+type(exc).__name__)
    return found,issues
current=[];historical=[];unverified=[];status={}
for bank in DOMAINS:
    hits,issues=discover(bank)
    extra,extra_issues=targeted(bank)
    hits+=extra;issues+=extra_issues;seen=set()
    for hit in hits[:120 if bank=='ActionForex' else 45]:
        url=hit['url']
        if url in seen:continue
        seen.add(url)
        item,error=verify(bank,url,hit['title'])
        if item:
            if item['age_days']>=0 and item['age_days']<=LIMITS[item['category']]:current.append(item)
            else:historical.append(item)
        else:
            unverified.append({'bank':bank,'title':hit['title'],'url':url,'snippet':hit['snippet'][:400],'reason':error,'date':None,'status':'unverified','pairs':pairs(hit['title']+' '+hit['snippet'])})
            if error:issues.append(error)
    a=sum(x['bank']==bank for x in current);h=sum(x['bank']==bank for x in historical);u=sum(x['bank']==bank for x in unverified)
    status[bank]=f'{a} aktuella, {h} historiska, {u} ej verifierade; '+(', '.join(dict.fromkeys(issues)) if issues else 'OK')
    logging.info('%s: %s',bank,status[bank])
# Limit each source to the newest two current analyses per explicitly named pair.
selected=set()
for bank in DOMAINS:
    for pair in WATCH:
        candidates=sorted((x for x in current if x['bank']==bank and pair in x['pairs']),
                          key=lambda x:x['date'],reverse=True)
        selected.update(x['url'] for x in candidates[:2])
current=[x for x in current if x['url'] in selected]
coverage={pair:{'count':sum(pair in x['pairs'] for x in current),
                'sources':sorted({x['bank'] for x in current if pair in x['pairs']}),
                'latest_date':max((x['date'] for x in current if pair in x['pairs']),default=None),
                'articles':[{'title':x['title'],'url':x['url'],'date':x['date'],'source':x['bank'],'category':x['category']} for x in sorted((y for y in current if pair in y['pairs']),key=lambda z:z['date'],reverse=True)]} for pair in WATCH}
for bank in DOMAINS:
    a=sum(x['bank']==bank for x in current)
    status[bank]=re.sub(r'^\d+ aktuella',str(a)+' aktuella',status[bank])
site=Path('site');site.mkdir(exist_ok=True)
css='body{font:16px system-ui;max-width:1050px;margin:auto;padding:24px;background:#f4f7fb;color:#1c2c45}section{background:white;border-radius:12px;padding:20px;margin:18px 0}article{padding:12px 0;border-top:1px solid #ddd}a{color:#0754a3}.warn{background:#fff3df;padding:12px;border-radius:8px}small{color:#555}table{width:100%;border-collapse:collapse}td,th{padding:8px;border-bottom:1px solid #ddd;text-align:left}'
parts=['<!doctype html><html lang="sv"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Forex Bankmonitor v14</title><style>'+css+'</style><h1>Forex Bankmonitor v14</h1><p>Bevakar '+html.escape(', '.join(WATCH))+'</p><p>Daglig: 3 dagar | Veckovis: 10 dagar | Långsiktig: 30 dagar.</p><p class="warn">Ej verifierade sökträffar är inte bankprognoser. Datum kommer från publikationer, inte sökindex.</p>']
parts.append('<section><h2>Täckning per valutapar</h2><table><tr><th>Valutapar</th><th>Aktuella</th><th>Källor</th><th>Senaste</th><th>Artiklar</th></tr>')
for pair,info in coverage.items():
    parts.append('<tr><td>'+html.escape(pair)+'</td><td>'+str(info['count'])+'</td><td>'+html.escape(', '.join(info['sources']) or 'Ingen aktuell analys')+'</td><td>'+html.escape(info['latest_date'] or '-')+'</td><td>'+''.join('<a href=\"'+html.escape(a['url'],quote=True)+'\">'+html.escape(a['title'])+'</a> ('+html.escape(a['source'])+')<br>' for a in info['articles'])+'</td></tr>')
parts.append('</table></section>')
def entry(x,history=False):
    return '<article><a href="'+html.escape(x['url'],quote=True)+'">'+html.escape(x['title'])+'</a><p>'+html.escape(x['summary'])+'</p><small>'+x['date']+' | '+x['category']+' | '+str(x['age_days'])+' dagar | '+html.escape(', '.join(x['pairs']) or 'Generell FX-analys')+'</small></article>'
for bank in DOMAINS:
    parts.append('<section><h2>'+('Bank: ' if bank in ('ING','UBS','Deutsche Bank','SEB','OCBC Bank') else 'Fristående analyskälla: ')+html.escape(bank)+'</h2><p>'+html.escape(status[bank])+'</p>')
    for cat in LIMITS:
        subset=[x for x in current if x['bank']==bank and x['category']==cat]
        parts.append('<h3>'+cat+' (max '+str(LIMITS[cat])+' dagar)</h3>')
        if not subset:parts.append('<p>Ingen aktuell bankanalys tillgänglig.</p>')
        for x in subset:parts.append(entry(x))
    parts.append('<h3>Historik, ej aktuell</h3>')
    subset=[x for x in historical if x['bank']==bank]
    if not subset:parts.append('<p>Inga äldre daterade artiklar i denna körning.</p>')
    for x in subset:parts.append(entry(x,True))
    parts.append('<h3>Identifierade publikationer, ej verifierade</h3>')
    subset=[x for x in unverified if x['bank']==bank]
    if not subset:parts.append('<p>Inga ej verifierade sökträffar.</p>')
    for x in subset:
        parts.append('<article><a href="'+html.escape(x['url'],quote=True)+'">'+html.escape(x['title'])+'</a><p>'+html.escape(x['snippet'])+'</p><small>Datum ej verifierat | '+html.escape(x['reason'] or 'okänd orsak')+'</small></article>')
    parts.append('</section>')
parts.append('</html>')
(site/'index.html').write_text('\n'.join(parts),encoding='utf-8')
(site/'latest.json').write_text(json.dumps({'updated':NOW.isoformat(),'watchlist':WATCH,'limits_days':LIMITS,'current':current,'history_this_run':historical,'unverified':unverified,'status':status,'coverage':coverage},ensure_ascii=False,indent=2),encoding='utf-8')
manual=os.getenv('GITHUB_EVENT_NAME')=='workflow_dispatch'
if (manual or (NOW.weekday()<5 and NOW.hour==8)) and all(os.getenv(k) for k in ['SMTP_HOST','SMTP_USER','SMTP_PASSWORD','SMTP_FROM','REPORT_TO']):
    msg=EmailMessage();msg['From']=os.environ['SMTP_FROM'];msg['To']=os.environ['REPORT_TO'];msg['Subject']='Forex Bankmonitor v14 '+NOW.strftime('%Y-%m-%d')
    lines=['Aktuella FX-analyser (daglig 3, veckovis 10, långsiktig 30 dagar).','']
    for bank in DOMAINS:
        lines.append(('Bank: ' if bank in ('ING','UBS','Deutsche Bank','SEB','OCBC Bank') else 'Fristående: ')+bank)
        for cat in LIMITS:
            matches=[x for x in current if x['bank']==bank and x['category']==cat]
            lines.append(cat+':')
            if not matches:lines.append('Ingen aktuell analys tillgänglig.')
            for x in matches:lines.extend([x['date']+' '+x['title'],x['url']])
        lines.append('')
    lines.append('Ej verifierade publikationer och historik finns på dashboarden.')
    msg.set_content('\n'.join(lines))
    with smtplib.SMTP(os.environ['SMTP_HOST'],int(os.getenv('SMTP_PORT','587')),timeout=30) as smtp:
        smtp.starttls();smtp.login(os.environ['SMTP_USER'],os.environ['SMTP_PASSWORD']);smtp.send_message(msg)
print('Hybrid v14:',len(current),'current;',len(historical),'historical;',len(unverified),'unverified;',status)
