#!/usr/bin/env python3
"""Forex Bankmonitor v19.1. Produces site/latest.json and site/index.html.
No SMTP here: keep v17 email_report.py and workflow unchanged.
"""
import os,re,json,time,html,logging,datetime as dt
from urllib.parse import urlparse,urljoin
import requests
from bs4 import BeautifulSoup

logging.basicConfig(level=logging.INFO,format='%(levelname)s %(message)s')
TODAY=dt.datetime.now(dt.timezone.utc).date()
PAIRS=['EUR/USD','GBP/USD','USD/JPY','USD/CHF','USD/CAD','AUD/USD','NZD/USD','EUR/GBP','EUR/JPY','GBP/JPY']
SOURCES={
 'ING':('think.ing.com',None), 'UBS':('ubs.com',None),
 'Deutsche Bank':('dbresearch.com',None),'SEB':('sebgroup.com',None),
 'OCBC Bank':('ocbc.com',None), 'FXStreet':('fxstreet.com',None),
 'RBC':('rbc.com','USD/CAD'),
 'MUFG':('mufgresearch.com','USD/JPY EUR/JPY'),
 'Westpac Australia':('westpaciq.com.au','AUD/USD'),
 'Barclays':('barclays.com','GBP/USD'),
 'NatWest':('natwest.com','GBP/USD'),
 'Lloyds Bank':('lloydsbank.com','GBP/USD'),
 'BNZ':('bnz.co.nz','NZD/USD'),
 'ASB':('asb.co.nz','NZD/USD'),
 'Westpac New Zealand':('westpac.co.nz','NZD/USD'),
}
INDEX={
 'MUFG':'https://www.mufgresearch.com/fx/',
 'BNZ':'https://www.bnz.co.nz/institutional-banking/research/publications',
 'ASB':'https://www.asb.co.nz/documents/economic-research/economic-weekly.html',
 'Westpac New Zealand':'https://www.westpac.co.nz/business/business-base/economics/economic-reports/',
 'Westpac Australia':'https://www.westpaciq.com.au/economics',
 'RBC':'https://www.rbc.com/economics/',
}
SESSION=requests.Session();SESSION.headers.update({'User-Agent':'Mozilla/5.0 (compatible; ForexBankmonitor/19.1; personal research)'})
CACHE={}; ARTICLES={}; UNVERIFIED={}; METRICS={}
def get(url):
 if url in CACHE:return CACHE[url]
 try:
  r=SESSION.get(url,timeout=(3,7));r.raise_for_status()
  if len(r.content)>2000000:raise ValueError('large response')
  CACHE[url]=r;return r
 except Exception as e:
  logging.info('Unavailable %s: %s',url,str(e)[:90]);CACHE[url]=None;return None

def date_from(text):
 if not text:return None
 for pattern in (r'\b(20\d{2})-(\d{2})-(\d{2})\b',r'\b(20\d{2})/(\d{2})/(\d{2})\b'):
  m=re.search(pattern,text)
  if m:
   try:return dt.date(*map(int,m.groups()))
   except ValueError:pass
 for fmt in ('%b %d, %Y','%B %d, %Y','%d %B %Y','%d %b %Y'):
  m=re.search(r'\b(?:\d{1,2} [A-Za-z]+ 20\d{2}|[A-Za-z]+ \d{1,2},? 20\d{2})\b',text)
  if m:
   try:return dt.datetime.strptime(m.group(),fmt).date()
   except ValueError:pass
 return None

def pairs_in(text):
 s=text.upper();out=[]
 for p in PAIRS:
  a,b=p.split('/')
  if re.search(r'(?<![A-Z])'+a+r'\s*[/\-]?\s*'+b+r'(?![A-Z])',s):out.append(p)
 return out

def extract(url,source):
 r=get(url)
 if not r or 'pdf' in r.headers.get('Content-Type','').lower():return None
 soup=BeautifulSoup(r.text,'html.parser')
 title=(soup.find('h1').get_text(' ',strip=True) if soup.find('h1') else (soup.title.get_text(' ',strip=True) if soup.title else url.rsplit('/',1)[-1]))[:190]
 for tag in soup(['script','style','nav','footer','header']):tag.decompose()
 body=soup.get_text(' ',strip=True)[:40000]
 pub=None
 for meta in soup.find_all('meta'):
  key=(meta.get('property') or meta.get('name') or '').lower()
  if any(x in key for x in ('published','date','pubdate')):
   pub=date_from(meta.get('content',''))
   if pub:break
 if not pub:
  for t in soup.find_all('time')[:4]:
   pub=date_from(t.get('datetime','')+' '+t.get_text(' ',strip=True))
   if pub:break
 if not pub:pub=date_from(url)
 if not pub and source=='ActionForex':
  m=re.search(r'\b([A-Z][a-z]{2})\s+(\d{1,2})\s+(\d{2}),\s*\d{2}:\d{2}\s*GMT',body[:1400])
  if m:
   try:pub=dt.datetime.strptime(' '.join(m.groups()),'%b %d %y').date()
   except ValueError:pass
 if not pub:pub=date_from(body[:450])
 if not pub and source=='ActionForex':
  for node in soup.select('.entry-date,.post-date,.td-post-date,.date,.entry-meta')[:8]:
   raw=node.get_text(' ',strip=True)
   m=re.search(r'\b([A-Z][a-z]{2})\s+(\d{1,2})\s+(\d{2})(?:,|\b)',raw)
   if m:
    try:pub=dt.datetime.strptime(' '.join(m.groups()),'%b %d %y').date();break
    except ValueError:pass
 matched=pairs_in(title) if source=='ActionForex' else pairs_in(title+' '+body[:16000])
 if source=='ActionForex' and not matched:matched=pairs_in(url)
 if not matched:return None
 freq='Weekly' if re.search(r'weekly|week ahead|markets outlook',title,re.I) else ('Daily' if re.search(r'daily|markets today|morning report',title,re.I) else 'Other')
 return {'bank':source,'title':title,'url':url,'date':pub.isoformat() if pub else None,'pairs':matched,'category':freq,'age_days':(TODAY-pub).days if pub else None}

def add(article):
 if not article:return
 key=article['url'].split('?')[0].rstrip('/')
 if key not in ARTICLES:ARTICLES[key]=article

def brave(q,limit=3):
 key=os.getenv('BRAVE_SEARCH_API_KEY','')
 if not key:return []
 try:
  r=SESSION.get('https://api.search.brave.com/res/v1/web/search',params={'q':q,'count':limit,'freshness':'pm'},headers={'X-Subscription-Token':key,'Accept':'application/json'},timeout=(3,7));r.raise_for_status()
  return [x.get('url') for x in r.json().get('web',{}).get('results',[]) if x.get('url')]
 except Exception as e:logging.warning('Brave search failed: %s',str(e)[:90]);return []

def collect_actionforex():
 """Diagnostic per-pair collection, logging each rejection with URL and reason."""
 from collections import Counter
 started=time.monotonic(); checked=0;discovered=0;accepted=0
 per_pair={}; reasons=Counter()
 base='https://www.actionforex.com/category/technical-outlook/'
 for pair in PAIRS:
  slug=pair.replace('/','').lower()
  index=urljoin(base,slug+'-outlook/')
  counts=Counter();candidates=[]
  response=get(index)
  if response is None:
   counts['index_unavailable']+=1
  else:
   soup=BeautifulSoup(response.text,'html.parser')
   for link in soup.select('a[href]'):
    url=urljoin(index,link['href']);label=link.get_text(' ',strip=True)
    path=urlparse(url).path.lower()
    if (urlparse(url).netloc.endswith('actionforex.com') and
        '/technical-outlook/' in path and slug+'-outlook/' in path and
        re.search(r'daily (outlook|report)',label+' '+path,re.I) and
        url not in candidates):candidates.append(url)
  discovered+=len(candidates)
  for url in candidates[:5]:
   if counts['accepted']>=2:break
   checked+=1;counts['checked']+=1
   response=get(url)
   if response is None:
    reason='article_unavailable';detail='HTTP/timeout';article=None
   else:
    article=extract(url,'ActionForex')
    if article is None:
     reason='parse_or_pair_missing';detail='No matching pair in article or unsupported content'
    elif pair not in article['pairs']:
     reason='wrong_pair';detail='detected='+','.join(article['pairs'])
    elif not article['date']:
     reason='missing_date';detail='No verified publication date'
    elif article['age_days']<0:
     reason='future_date';detail='date='+article['date']
    elif article['age_days']>10:
     reason='too_old';detail='date='+article['date']+' age='+str(article['age_days'])
    else:
     reason='accepted';detail='date='+article['date']
   counts[reason]+=1;reasons[reason]+=1
   logging.info('ActionForex %s %s: %s | %s',pair,reason,detail,url)
   if reason=='accepted':
    article['pairs']=[pair];add(article);accepted+=1
  per_pair[pair]={'discovered':len(candidates),'checked':counts['checked'],
                  'accepted':counts['accepted'],
                  'rejected':{k:v for k,v in counts.items() if k not in ('checked','accepted')}}
  logging.info('ActionForex summary %s: %s',pair,per_pair[pair])
 METRICS['ActionForex']={'seconds':round(time.monotonic()-started,1),
    'checked':checked,'discovered':discovered,'accepted':accepted,
    'rejections':{k:v for k,v in reasons.items() if k!='accepted'},
    'per_pair':per_pair}

def collect_source(name,domain,focus):
 started=time.monotonic();found=[]
 if name in INDEX:
  r=get(INDEX[name])
  if r:
   soup=BeautifulSoup(r.text,'html.parser')
   for a in soup.select('a[href]'):
    u=urljoin(INDEX[name],a['href']);text=a.get_text(' ',strip=True)
    if domain in urlparse(u).netloc and re.search(r'fx|currency|market|research|weekly|daily|economic|outlook|yen|dollar|commentary',text+' '+u,re.I) and u not in found:found.append(u)
 # Search publisher-specific current material, but verify publication on original pages.
 searches=([focus] if focus else ['FX currency forecast'])
 for f in searches:
  found+=brave('site:'+domain+' '+f+' FX daily weekly market analysis',3)
 checked=0
 for u in dict.fromkeys(found):
  if checked>=8:break
  if not u or '.pdf' in urlparse(u).path.lower():continue
  checked+=1
  if name in ('UBS','FXStreet'):
   UNVERIFIED[u]={'bank':name,'url':u,'title':u.rsplit('/',1)[-1].replace('-',' ')[:120]};continue
  a=extract(u,name)
  if a and (not focus or set(a['pairs'])&set(focus.split())):add(a)
  elif not a:UNVERIFIED[u]={'bank':name,'url':u,'title':u.rsplit('/',1)[-1].replace('-',' ')[:120]}
 METRICS[name]={'seconds':round(time.monotonic()-started,1),'checked':checked,'discovered':len(set(found))}

def main():
 t=time.monotonic();collect_actionforex()
 for name,(domain,focus) in SOURCES.items():collect_source(name,domain,focus)
 current=[];historical=[]
 for a in ARTICLES.values():
  if a['age_days'] is None or a['age_days']<0 or a['age_days']>30:
   UNVERIFIED[a['url']]={'bank':a['bank'],'url':a['url'],'title':a['title']};continue
  (current if a['age_days']<=10 else historical).append(a)
 current.sort(key=lambda x:x['date'],reverse=True);historical.sort(key=lambda x:x['date'],reverse=True)
 os.makedirs('site',exist_ok=True)
 data={'updated':dt.datetime.now(dt.timezone.utc).isoformat(),'watchlist':PAIRS,'current':current,'historical':historical,'unverified':list(UNVERIFIED.values()),'performance':METRICS,'freshness_days':{'daily':3,'weekly':10,'historical':30}}
 with open('site/latest.json','w',encoding='utf-8') as f:json.dump(data,f,ensure_ascii=False,indent=2)
 esc=html.escape
 cards=[]
 for p in PAIRS:
  entries=[a for a in current if p in a['pairs']]
  links=''.join('<li><a href="'+esc(a['url'],quote=True)+'" target="_blank" rel="noopener">'+esc(a['title'])+'</a><br><small>'+esc(a['bank'])+' | '+esc(a['date'])+' | '+esc(a['category'])+'</small></li>' for a in entries)
  cards.append('<section class="card"><h2>'+esc(p)+'</h2><p class="'+('ok' if entries else 'missing')+'">'+(str(len(entries))+' aktuella analyser' if entries else 'Ingen aktuell verifierad analys')+'</p><ul>'+links+'</ul></section>')
 document='''<!doctype html><html lang="sv"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Forex Bankmonitor v19.1</title><style>body{font:16px system-ui;background:#f2f5fa;color:#17263d;max-width:1120px;margin:auto;padding:24px}header{background:#122947;color:white;border-radius:16px;padding:25px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:15px;margin-top:20px}.card{background:white;border-radius:14px;padding:18px;box-shadow:0 2px 8px #ddd}.ok{color:#17633c}.missing{color:#946300}li{margin:12px 0}a{color:#1765a5}small{color:#54657c}</style><header><h1>Forex Bankmonitor v19.1</h1><p>10 valutapar · verifierade originaldatum · ingen AI-analys</p><p>Uppdaterad: '''+esc(data['updated'])+'''</p><p>'''+str(len(current))+''' aktuella · '''+str(len(historical))+''' historiska · '''+str(len(UNVERIFIED))+''' ej verifierade</p></header><main class="grid">'''+''.join(cards)+'''</main><details><summary>Historiska och ej verifierade</summary><p>Historiska: '''+str(len(historical))+'''. Ej verifierade: '''+str(len(UNVERIFIED))+'''. <a href="latest.json">Visa JSON</a></p></details></html>'''
 with open('site/index.html','w',encoding='utf-8') as f:f.write(document)
 print('Hybrid v19.1:',len(current),'current;',len(historical),'historical;',len(UNVERIFIED),'unverified')
 print('Performance v19.1:',METRICS,'total seconds',round(time.monotonic()-t,1))
if __name__=='__main__':main()
