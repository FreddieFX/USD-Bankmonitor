"""Forex Bankmonitor v16: 12 pairs, fast source discovery, verified dates, no AI."""
import os,re,json,html,time,logging,smtplib
from pathlib import Path
from datetime import datetime,date
from zoneinfo import ZoneInfo
from urllib.parse import urlparse,urljoin
from io import BytesIO
from email.message import EmailMessage
import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader
logging.basicConfig(level=logging.INFO,format='%(levelname)s %(message)s')
NOW=datetime.now(ZoneInfo('Europe/Stockholm'))
PAIRS=['EUR/USD','GBP/USD','USD/JPY','USD/CHF','USD/CAD','AUD/USD','NZD/USD','EUR/GBP','EUR/JPY','GBP/JPY','EUR/SEK','USD/SEK']
LIMITS={'Daglig':3,'Veckovis':10,'Långsiktig':30}
BANKS=['ING','UBS','Deutsche Bank','SEB','OCBC Bank']
SOURCES={
 'ING':['think.ing.com'],'UBS':['ubs.com'],'Deutsche Bank':['dbresearch.com','dbresearch.de'],
 'SEB':['sebgroup.com','research.sebgroup.com'],'OCBC Bank':['ocbc.com'],
 'ActionForex':['actionforex.com'],'FXStreet':['fxstreet.com']}
QUERIES={
 'UBS':['site:ubs.com/global/en/wealthmanagement/insights/ currency outlook'],
 'Deutsche Bank':['site:dbresearch.com foreign exchange FX dollar outlook'],
 'SEB':['site:sebgroup.com valuta EUR/SEK USD/SEK outlook'],
 'OCBC Bank':['site:ocbc.com/group/research FX daily market outlook'],
 'FXStreet':['site:fxstreet.com/analysis/ forex EUR/USD USD/JPY'],
 'ActionForex':['site:actionforex.com/contributors/technical-analysis/ "NZD/USD"']}
FX=re.compile(r'\b(?:FX|forex|foreign exchange|currenc\w*|valuta\w*|krona\w*|kronan|växelkurs\w*|dollar|outlook|technical)\b',re.I)
SESSION=requests.Session();SESSION.headers['User-Agent']='Mozilla/5.0 (compatible; ForexBankmonitor/16)'
METRICS={};CACHE={}
def allowed(source,url):
 p=urlparse(url)
 return p.scheme=='https' and any(p.hostname==d or p.hostname.endswith('.'+d) for d in SOURCES[source]) if p.hostname else False
def fetch(url):
 if url in CACHE:return CACHE[url]
 try:
  r=SESSION.get(url,timeout=(4,8),allow_redirects=True,stream=True)
  r.raise_for_status()
  size=0;chunks=[]
  for chunk in r.iter_content(65536):
   size+=len(chunk)
   if size>8*1024*1024:raise ValueError('file exceeds 8 MB')
   chunks.append(chunk)
  data=b''.join(chunks)
  out=(data,r.headers.get('Content-Type','').lower(),None)
 except (requests.RequestException,ValueError) as exc:out=(None,'',type(exc).__name__+': '+str(exc)[:90])
 CACHE[url]=out
 return out
def parse_date(raw):
 raw=str(raw or '')
 m=re.search(r'(20\d{2})-(\d\d)-(\d\d)',raw)
 if m:
  try:return date(*map(int,m.groups()))
  except ValueError:return None
 months={'jan':1,'feb':2,'mar':3,'apr':4,'may':5,'jun':6,'jul':7,'aug':8,'sep':9,'oct':10,'nov':11,'dec':12}
 m=re.search(r'\b('+ '|'.join(months)+r')[a-z]*\s+(\d{1,2})[, ]+([12]\d{3})',raw,re.I)
 if m:
  try:return date(int(m[3]),months[m[1].lower()[:3]],int(m[2]))
  except ValueError:return None
 return None
def matched_pairs(text):
 t=text.upper();return [p for p in PAIRS if re.search(r'(?<![A-Z])'+re.escape(p).replace('/',r'\s*/?\s*')+r'(?![A-Z])',t)]
def category(title):
 if re.search(r'\b(daily|daglig|intraday|morning)\b',title,re.I):return 'Daglig'
 if re.search(r'\b(weekly|week|veck|ögat)\w*',title,re.I):return 'Veckovis'
 return 'Långsiktig'
def verify(source,hit):
 url=hit['url']
 if not allowed(source,url):return None,'publisher domain mismatch'
 data,ctype,error=fetch(url)
 if error:return None,error
 if data.startswith(b'%PDF-'):
  try:
   reader=PdfReader(BytesIO(data),strict=False)
   text=' '.join((p.extract_text() or '') for p in reader.pages[:5])[:10000]
   published=parse_date(text[:500]);title=hit['title'];summary=text[:350]
  except Exception as exc:return None,'PDF parse '+type(exc).__name__
 elif 'html' in ctype or data.lstrip()[:30].lower().startswith(b'<!doctype html'):
  soup=BeautifulSoup(data,'html.parser')
  title=(soup.title.get_text(' ',strip=True) if soup.title else hit['title'])[:180]
  summary=(soup.select_one('meta[name="description"]') or {}).get('content','')[:400]
  dates=[]
  for selector,attr in [('meta[property="article:published_time"]','content'),('meta[name="date"]','content'),('meta[itemprop="datePublished"]','content'),('time[datetime]','datetime')]:
   dates.extend(parse_date(t.get(attr)) for t in soup.select(selector))
  for node in soup.select('script[type="application/ld+json"]'):
   try:
    obj=json.loads(node.get_text());objs=obj if isinstance(obj,list) else [obj]
    dates.extend(parse_date(o.get('datePublished')) for o in objs if isinstance(o,dict))
   except (ValueError,TypeError):pass
  published=next((d for d in dates if d and d<=NOW.date()),None)
  text=soup.get_text(' ',strip=True)[:8000]
 else:return None,'not a valid HTML/PDF response'
 if not published:return None,'publication date not verified'
 if not (FX.search(title+' '+summary) or matched_pairs(title+' '+summary)):
  return None,'not FX-related'
 age=(NOW.date()-published).days
 if age<0:return None,'future publication date'
 # Pair attribution only from title or short editorial description, not entire page.
 pairlist=matched_pairs(title) or matched_pairs(title+' '+summary)
 return {'bank':source,'source_type':'Bankanalys' if source in BANKS else 'Fristående analys',
         'title':title,'url':url,'date':published.isoformat(),'age_days':age,
         'category':category(title),'pairs':pairlist,'summary':summary,'format':'PDF' if data.startswith(b'%PDF-') else 'HTML'},None
def brave(source):
 key=os.getenv('BRAVE_SEARCH_API_KEY')
 if not key:return [],['Brave API key missing']
 hits=[];issues=[]
 for q in QUERIES.get(source,[]):
  try:
   r=SESSION.get('https://api.search.brave.com/res/v1/web/search',headers={'X-Subscription-Token':key,'Accept':'application/json'},params={'q':q,'count':10,'freshness':'pm'},timeout=(4,8))
   r.raise_for_status()
   for row in r.json().get('web',{}).get('results',[]):
    url=row.get('url','');title=BeautifulSoup(row.get('title',''),'html.parser').get_text(' ',strip=True)
    snippet=BeautifulSoup(row.get('description',''),'html.parser').get_text(' ',strip=True)
    if allowed(source,url) and (FX.search(title+' '+snippet) or matched_pairs(title+' '+snippet)):
     hits.append({'url':url,'title':title,'snippet':snippet})
  except (requests.RequestException,ValueError,TypeError) as exc:issues.append('Brave '+type(exc).__name__)
 return hits,issues
def discover(source):
 if source=='ActionForex':
  index='https://www.actionforex.com/category/technical-outlook/'
 elif source=='ING':
  index='https://think.ing.com/articles/'
 else:return brave(source)
 data,ctype,error=fetch(index)
 if error:
  if source=='ActionForex':return brave(source)
  return [],['index '+error]
 soup=BeautifulSoup(data,'html.parser');hits=[]
 for a in soup.select('a[href]'):
  url=urljoin(index,a['href']).split('#')[0];title=a.get_text(' ',strip=True)
  if not allowed(source,url):continue
  path=urlparse(url).path
  if source=='ActionForex' and '/technical-outlook/' in path and re.search(r'/\d+-',path) and matched_pairs(title):
   hits.append({'url':url,'title':title,'snippet':''})
  elif source=='ING' and ('/articles/fx-daily-' in path or '/articles/fx-outlook-' in path):
   hits.append({'url':url,'title':title,'snippet':''})
 return hits,[]
current=[];historical=[];unverified=[];status={}
for source in SOURCES:
 start=time.monotonic();hits,issues=discover(source);seen=set()
 # Blocked publishers: discovery only, never retry known 403 article endpoints.
 if source in ('UBS','FXStreet'):
  for hit in hits[:15]:
   if hit['url'] in seen:continue
   seen.add(hit['url']);unverified.append({'bank':source,**hit,'reason':'Originalsidan blockerar automatisk åtkomst; ej verifierad','pairs':matched_pairs(hit['title']+' '+hit['snippet'])})
 else:
  limit=30 if source=='ActionForex' else 10 if source=='ING' else 8
  for hit in hits[:limit]:
   if hit['url'] in seen:continue
   seen.add(hit['url']);item,error=verify(source,hit)
   if item:
    (current if item['age_days']<=LIMITS[item['category']] else historical).append(item)
   else:
    unverified.append({'bank':source,**hit,'reason':error,'pairs':matched_pairs(hit['title']+' '+hit['snippet'])})
    if error and len(issues)<3:issues.append(error)
 # No DXY queries or reporting. Keep only two latest per source and pair.
 elapsed=round(time.monotonic()-start,1)
 METRICS[source]={'seconds':elapsed,'checked':len(seen),'discovered':len(hits)}
 status[source]=f'{sum(x["bank"]==source for x in current)} aktuella, {sum(x["bank"]==source for x in historical)} historiska, {sum(x["bank"]==source for x in unverified)} ej verifierade; '+('; '.join(dict.fromkeys(issues)) if issues else 'OK')
 logging.info('%s: %s (%.1f s, %d kontrollerade)',source,status[source],elapsed,len(seen))
chosen=set()
for source in SOURCES:
 for pair in PAIRS:
  arr=sorted((x for x in current if x['bank']==source and pair in x['pairs']),key=lambda x:x['date'],reverse=True)
  chosen.update(x['url'] for x in arr[:2])
current=[x for x in current if x['url'] in chosen]
coverage={pair:{'count':sum(pair in x['pairs'] for x in current),'sources':sorted({x['bank'] for x in current if pair in x['pairs']}),
 'latest_date':max((x['date'] for x in current if pair in x['pairs']),default=None),
 'articles':[{'title':x['title'],'url':x['url'],'date':x['date'],'source':x['bank'],'category':x['category']} for x in current if pair in x['pairs']]} for pair in PAIRS}
site=Path('site');site.mkdir(exist_ok=True)
esc=html.escape
css="""
:root{color-scheme:light}*{box-sizing:border-box}body{margin:0;background:#f3f6fb;color:#182d45;font:15px/1.55 system-ui,Segoe UI,sans-serif}
header{background:linear-gradient(120deg,#0b3154,#12667b);color:white;padding:36px max(22px,calc((100vw - 1160px)/2))}
header h1{margin:0;font-size:2rem}header p{opacity:.9;margin-bottom:0}
main{max-width:1160px;margin:auto;padding:24px 18px 50px}.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:12px;margin:0 0 26px}
.stat,.pair-card,.panel{background:white;border:1px solid #e0e7f0;border-radius:14px;box-shadow:0 2px 9px #1232;padding:20px}
.stat strong{display:block;font-size:1.7rem;color:#0c526f}.stat span{color:#52657b}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(315px,1fr));gap:16px}
.pair-card{scroll-margin-top:16px}.pair-card h3{font-size:1.35rem;margin:0}.pair-head{display:flex;justify-content:space-between;align-items:center;gap:12px}
.badge{border-radius:999px;padding:4px 10px;font-size:.78rem;font-weight:700;white-space:nowrap}.ok{background:#d9f6e8;color:#075d39}.missing{background:#fff0d7;color:#8b5100}
.meta{color:#58697b;font-size:.88rem;margin:8px 0 14px}.analysis{border-top:1px solid #e7ecf3;padding:13px 0}.analysis a{font-weight:650;color:#07669b;text-decoration:none}.analysis a:hover{text-decoration:underline}
.analysis small{display:block;color:#657489;margin-top:4px}.empty{background:#f8fafc;padding:13px;border-radius:9px;color:#56677a}
.panel{margin-top:24px}.panel h2{margin-top:0}details{padding:10px 0;border-top:1px solid #e6edf3}summary{cursor:pointer;font-weight:650}
.list-item{padding:9px 0;border-bottom:1px solid #edf0f5}.list-item a{color:#086494}.list-item small{display:block;color:#667}
footer{color:#64758a;margin:28px 0 0;font-size:.9rem}nav a{display:inline-block;color:white;border:1px solid #8cb9c7;border-radius:8px;padding:4px 9px;margin:5px 5px 0 0;text-decoration:none}
@media(max-width:600px){header{padding:26px 18px}.grid{grid-template-columns:1fr}.pair-card{padding:16px}}
"""
parts=['<!doctype html><html lang="sv"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Forex Bankmonitor v16</title><style>'+css+'</style></head><body>']
parts.append('<header><h1>Forex Bankmonitor</h1><p>12 valutapar | Senast uppdaterad '+esc(NOW.strftime('%Y-%m-%d %H:%M'))+' (Stockholm)</p><nav>')
for pair in PAIRS:parts.append('<a href="#'+pair.replace('/','-')+'">'+esc(pair)+'</a>')
parts.append('</nav></header><main>')
covered=sum(bool(coverage[p]['count']) for p in PAIRS)
parts.append('<div class="stats">')
for value,label in [(covered,'Valutapar med aktuella analyser'),(len(PAIRS)-covered,'Valutapar utan aktuell analys'),(len(current),'Verifierade analyser'),(len(unverified),'Ej verifierade sökträffar')]:
 parts.append('<div class="stat"><strong>'+str(value)+'</strong><span>'+esc(label)+'</span></div>')
parts.append('</div><h2>Analyser per valutapar</h2><div class="grid">')
for pair in PAIRS:
 info=coverage[pair]
 articles=sorted((x for x in current if pair in x['pairs']),key=lambda x:x['date'],reverse=True)
 parts.append('<section class="pair-card" id="'+pair.replace('/','-')+'"><div class="pair-head"><h3>'+esc(pair)+'</h3><span class="badge '+('ok' if articles else 'missing')+'">'+(str(len(articles))+' aktuella' if articles else 'Saknar analys')+'</span></div>')
 parts.append('<p class="meta">Senaste: '+esc(info['latest_date'] or 'Ingen')+' | Källor: '+esc(', '.join(info['sources']) or 'Inga')+'</p>')
 if not articles:parts.append('<p class="empty">Ingen aktuell verifierad analys tillgänglig för detta valutapar.</p>')
 for x in articles:
  parts.append('<div class="analysis"><a href="'+esc(x['url'],quote=True)+'" target="_blank" rel="noopener noreferrer">'+esc(x['title'])+'</a><small>'+esc(x['bank'])+' · '+esc(x['date'])+' · '+esc(x['category'])+' · '+str(x['age_days'])+' dagar gammal</small></div>')
 parts.append('</section>')
parts.append('</div><section class="panel"><h2>Identifierade men ej verifierade publikationer</h2><p>Dessa är endast sökträffar. Innehåll och datum har inte verifierats och räknas inte som aktuella analyser.</p>')
for source in SOURCES:
 hits=[x for x in unverified if x['bank']==source]
 if not hits:continue
 parts.append('<details><summary>'+esc(source)+' ('+str(len(hits))+')</summary>')
 for x in hits:
  parts.append('<div class="list-item"><a href="'+esc(x['url'],quote=True)+'" target="_blank" rel="noopener noreferrer">'+esc(x['title'])+'</a><small>'+esc(x.get('reason') or 'Ej verifierad')+'</small></div>')
 parts.append('</details>')
parts.append('</section><section class="panel"><h2>Historiska analyser</h2><p>Äldre rapporter visas separat och räknas inte som aktuella.</p>')
for source in SOURCES:
 hits=[x for x in historical if x['bank']==source]
 if not hits:continue
 parts.append('<details><summary>'+esc(source)+' ('+str(len(hits))+')</summary>')
 for x in hits:
  parts.append('<div class="list-item"><a href="'+esc(x['url'],quote=True)+'" target="_blank" rel="noopener noreferrer">'+esc(x['title'])+'</a><small>'+esc(x['date'])+' · '+esc(x['category'])+'</small></div>')
 parts.append('</details>')
parts.append('</section><section class="panel"><h2>Källstatus och prestanda</h2>')
for source,m in METRICS.items():
 parts.append('<details><summary>'+esc(source)+' · '+str(m['seconds'])+' sekunder · '+str(m['checked'])+' kontrollerade länkar</summary><p>'+esc(status[source])+'</p></details>')
parts.append('</section><footer>Publiceringsdatum styr aktualitet: daglig 3 dagar, veckovis 10 dagar, långsiktig 30 dagar. Detta är en källöversikt, inte investeringsrådgivning.</footer></main></body></html>')
(site/'index.html').write_text('\n'.join(parts),encoding='utf-8')
(site/'latest.json').write_text(json.dumps({'updated':NOW.isoformat(),'watchlist':PAIRS,'limits_days':LIMITS,'current':current,'history_this_run':historical,'unverified':unverified,'coverage':coverage,'status':status,'performance':METRICS},ensure_ascii=False,indent=2),encoding='utf-8')
manual=os.getenv('GITHUB_EVENT_NAME')=='workflow_dispatch'
if (manual or (NOW.weekday()<5 and NOW.hour==8)) and all(os.getenv(k) for k in ['SMTP_HOST','SMTP_USER','SMTP_PASSWORD','SMTP_FROM','REPORT_TO']):
 msg=EmailMessage();msg['From']=os.environ['SMTP_FROM'];msg['To']=os.environ['REPORT_TO'];msg['Subject']='Forex Bankmonitor v16 '+NOW.strftime('%Y-%m-%d')
 lines=['Aktuella verifierade FX-analyser. 12 valutapar.','']
 for pair in PAIRS:
  lines.append(pair+':')
  items=[x for x in current if pair in x['pairs']]
  if not items:lines.append('Ingen aktuell verifierad analys tillgänglig.')
  for x in items:lines.extend([x['date']+' | '+x['bank']+' | '+x['title'],x['url']])
  lines.append('')
 lines.append('Historik och ej verifierade träffar finns på dashboarden.')
 msg.set_content('\n'.join(lines))
 with smtplib.SMTP(os.environ['SMTP_HOST'],int(os.getenv('SMTP_PORT','587')),timeout=25) as smtp:
  smtp.starttls();smtp.login(os.environ['SMTP_USER'],os.environ['SMTP_PASSWORD']);smtp.send_message(msg)
print('Hybrid v16:',len(current),'current;',len(historical),'historical;',len(unverified),'unverified;',status)
print('Performance v16:',METRICS)
