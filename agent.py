#!/usr/bin/env python3
"""Forex Bankmonitor 19.3: ActionForex per pair + Brave-first NZD/USD.
Writes site/latest.json and site/index.html for existing v17 mail and Pages workflow.
"""
import os,re,json,time,html,logging,datetime as dt
from io import BytesIO
from urllib.parse import urlparse,urljoin
from collections import Counter
import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader
logging.basicConfig(level=logging.INFO,format='%(levelname)s %(message)s')
TODAY=dt.datetime.now(dt.timezone.utc).date()
PAIRS=['EUR/USD','GBP/USD','USD/JPY','USD/CHF','USD/CAD','AUD/USD','NZD/USD','EUR/GBP','EUR/JPY','GBP/JPY']
BANKS={'ING':('think.ing.com',None),'UBS':('ubs.com',None),'Deutsche Bank':('dbresearch.com',None),'SEB':('sebgroup.com',None),'OCBC Bank':('ocbc.com',None),'FXStreet':('fxstreet.com',None),'RBC':('rbc.com','USD/CAD'),'MUFG':('mufgresearch.com','USD/JPY EUR/JPY'),'Westpac Australia':('westpaciq.com.au','AUD/USD'),'Barclays':('barclays.com','GBP/USD'),'NatWest':('natwest.com','GBP/USD'),'Lloyds Bank':('lloydsbank.com','GBP/USD')}
INDEX={'MUFG':'https://www.mufgresearch.com/fx/','RBC':'https://www.rbc.com/economics/','Westpac Australia':'https://www.westpaciq.com.au/economics'}
NZBANKS={'BNZ':'bnz.co.nz','ASB':'asb.co.nz','Westpac New Zealand':'westpac.co.nz'}
SESSION=requests.Session();SESSION.headers.update({'User-Agent':'Mozilla/5.0 (compatible; ForexBankmonitor/19.3)'})
CACHE={};ARTICLES={};UNVERIFIED={};PERFORMANCE={}
def fetch(url,timeout=(3,7)):
 if url in CACHE:return CACHE[url]
 try:
  r=SESSION.get(url,timeout=timeout);r.raise_for_status()
  if len(r.content)>2000000:raise ValueError('too large')
  CACHE[url]=r;return r
 except Exception as e:
  logging.info('Unavailable %s: %s',url,str(e)[:100]);CACHE[url]=None;return None
def parse_date(s):
 if not s:return None
 for p in (r'\b(20\d{2})[-/](\d{2})[-/](\d{2})\b',):
  m=re.search(p,s)
  if m:
   try:return dt.date(*map(int,m.groups()))
   except ValueError:pass
 for pattern,fmt in ((r'\b[A-Z][a-z]{2}\s+\d{1,2}\s+\d{2}(?=,|\b)','%b %d %y'),(r'\b[A-Z][a-z]{2}\s+\d{1,2},?\s+20\d{2}\b','%b %d %Y'),(r'\b[A-Z][a-z]+\s+\d{1,2},?\s+20\d{2}\b','%B %d %Y'),(r'\b\d{1,2}[- ](?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*[- ]20\d{2}\b','%d %b %Y')):
  m=re.search(pattern,s)
  if m:
   try:return dt.datetime.strptime(m.group().replace(',','').replace('-',' '),fmt).date()
   except ValueError:pass
 return None
def pairs(text):
 return [p for p in PAIRS if re.search(r'(?<![A-Z])'+p[:3]+r'\s*[/\-]?\s*'+p[-3:]+r'(?![A-Z])',text.upper())]
def article(url,bank,main_pair=None,timeout=(3,7)):
 r=fetch(url,timeout)
 if r is None:return None,'unavailable'
 if r.content.startswith(b'%PDF'):
  try:body=' '.join(p.extract_text() or '' for p in PdfReader(BytesIO(r.content)).pages[:3])[:16000]
  except Exception:return None,'pdf_unreadable'
  title=body[:120];date=parse_date(body[:1300]) or parse_date(url)
 else:
  soup=BeautifulSoup(r.text,'html.parser');h=soup.find('h1')
  title=h.get_text(' ',strip=True) if h else (soup.title.get_text(' ',strip=True) if soup.title else '')
  date=None
  for m in soup.find_all('meta'):
   k=(m.get('property') or m.get('name') or '').lower()
   if any(x in k for x in ('published','pubdate','date')):
    date=parse_date(m.get('content',''))
    if date:break
  if date is None:
   for t in soup.find_all('time')[:5]:
    date=parse_date(t.get('datetime','')+' '+t.get_text(' ',strip=True))
    if date:break
  for t in soup(['script','style','nav','footer','header']):t.decompose()
  body=soup.get_text(' ',strip=True)[:16000]
  if date is None:date=parse_date(body[:500]) or parse_date(url)
 found=pairs(title) if bank=='ActionForex' else pairs(title+' '+body[:10000])
 if main_pair:
  if main_pair not in found and not re.search(re.escape(main_pair.replace('/','')),title+' '+body[:10000],re.I):return None,'wrong_pair'
  found=[main_pair]
 if not found:return None,'no_pair'
 if date is None:return None,'missing_date'
 age=(TODAY-date).days
 if age<0:return None,'future_date'
 if age>30:return None,'too_old'
 return {'bank':bank,'title':title[:180],'url':url,'date':date.isoformat(),'pairs':found,'category':'Weekly' if re.search('weekly|week ahead|outlook',title,re.I) and bank!='ActionForex' else 'Daily','age_days':age},None
def add(a):
 if a:ARTICLES.setdefault(a['url'].split('?')[0].rstrip('/'),a)
def brave(query,count=5):
 key=os.getenv('BRAVE_SEARCH_API_KEY')
 if not key:return []
 try:
  r=SESSION.get('https://api.search.brave.com/res/v1/web/search',params={'q':query,'count':count,'freshness':'pm'},headers={'X-Subscription-Token':key,'Accept':'application/json'},timeout=(2,4));r.raise_for_status()
  return r.json().get('web',{}).get('results',[])
 except Exception as e:logging.warning('Brave error: %s',str(e)[:100]);return []
def actionforex():
 start=time.monotonic();total=Counter();per={}
 for pair in PAIRS:
  slug=pair.replace('/','').lower();index=f'https://www.actionforex.com/category/technical-outlook/{slug}-outlook/'
  r=fetch(index);urls=[];stats=Counter()
  if r:
   soup=BeautifulSoup(r.text,'html.parser')
   for a in soup.select('a[href]'):
    u=urljoin(index,a['href']);path=urlparse(u).path.lower()
    if urlparse(u).netloc.endswith('actionforex.com') and '/technical-outlook/' in path and slug+'-outlook/' in path and re.search(r'daily (outlook|report)',a.get_text(' ',strip=True)+' '+path,re.I) and u not in urls:urls.append(u)
  else:stats['index_unavailable']+=1
  for u in urls[:5]:
   if stats['accepted']>=2:break
   stats['checked']+=1;a,reason=article(u,'ActionForex',pair)
   if reason:stats[reason]+=1;logging.info('ActionForex %s REJECTED %s %s',pair,reason,u)
   elif a['age_days']>10:stats['too_old']+=1
   else:add(a);stats['accepted']+=1
  stats['discovered']=len(urls);per[pair]=dict(stats);total.update(stats)
  logging.info('ActionForex %s: %s',pair,dict(stats))
 PERFORMANCE['ActionForex']={'seconds':round(time.monotonic()-start,1),'checked':total['checked'],'discovered':total['discovered'],'accepted':total['accepted'],'per_pair':per}
def existing_banks():
 for bank,(domain,focus) in BANKS.items():
  start=time.monotonic();urls=[]
  if bank in INDEX:
   r=fetch(INDEX[bank])
   if r:
    for a in BeautifulSoup(r.text,'html.parser').select('a[href]'):
     u=urljoin(INDEX[bank],a['href'])
     if domain in urlparse(u).netloc and re.search('fx|currency|market|research|weekly|daily|outlook',u+' '+a.get_text(' ',strip=True),re.I) and u not in urls:urls.append(u)
  q=f'site:{domain} '+(focus or 'FX currency')+' daily weekly analysis'
  for x in brave(q,3):
   u=x.get('url','')
   if domain in urlparse(u).netloc and u not in urls:urls.append(u)
  checked=0
  for u in urls[:8]:
   checked+=1
   if bank in ('UBS','FXStreet'):
    UNVERIFIED[u]={'bank':bank,'url':u,'title':u.rsplit('/',1)[-1],'reason':'source_access_not_verified'};continue
   a,reason=article(u,bank)
   if a and (not focus or set(a['pairs'])&set(focus.split())):add(a)
   elif reason:UNVERIFIED[u]={'bank':bank,'url':u,'title':u.rsplit('/',1)[-1],'reason':reason}
  PERFORMANCE[bank]={'seconds':round(time.monotonic()-start,1),'discovered':len(urls),'checked':checked}
def nzd_brave():
 for bank,domain in NZBANKS.items():
  start=time.monotonic();stats=Counter();hits=[];seen=set()
  for period in ('daily','weekly'):
   for x in brave(f'site:{domain} "NZD/USD" {period} currency market report',5):
    u=x.get('url','');host=urlparse(u).netloc.lower()
    if u not in seen and (host==domain or host.endswith('.'+domain)):
     seen.add(u);hits.append(x)
  stats['discovered']=len(hits)
  for x in hits[:3]:
   u=x['url'];stats['checked']+=1
   a,reason=article(u,bank,'NZD/USD',timeout=(2,4))
   if a:add(a);stats['accepted']+=1;logging.info('NZD/USD %s ACCEPTED %s',bank,u)
   else:
    stats[reason]+=1;UNVERIFIED[u]={'bank':bank,'url':u,'title':x.get('title','')[:160],'pairs':['NZD/USD'],'reason':reason}
    logging.info('NZD/USD %s UNVERIFIED %s %s',bank,reason,u)
  for x in hits[3:]:
   u=x['url'];UNVERIFIED.setdefault(u,{'bank':bank,'url':u,'title':x.get('title','')[:160],'pairs':['NZD/USD'],'reason':'not_checked_limit'})
  PERFORMANCE[bank]={'seconds':round(time.monotonic()-start,1),'discovered':stats['discovered'],'checked':stats['checked'],'accepted':stats['accepted'],'rejections':{k:v for k,v in stats.items() if k not in ('discovered','checked','accepted')}}
def main():
 start=time.monotonic();actionforex();existing_banks();nzd_brave()
 current=sorted((a for a in ARTICLES.values() if a['age_days']<=10),key=lambda a:a['date'],reverse=True)
 historical=sorted((a for a in ARTICLES.values() if a['age_days']>10),key=lambda a:a['date'],reverse=True)
 data={'updated':dt.datetime.now(dt.timezone.utc).isoformat(),'watchlist':PAIRS,'current':current,'historical':historical,'unverified':list(UNVERIFIED.values()),'performance':PERFORMANCE}
 os.makedirs('site',exist_ok=True)
 with open('site/latest.json','w',encoding='utf-8') as f:json.dump(data,f,ensure_ascii=False,indent=2)
 esc=html.escape;cards=[]
 for p in PAIRS:
  arr=[a for a in current if p in a['pairs']]
  pending=[a for a in UNVERIFIED.values() if p in a.get('pairs',[])]
  status=('Verifierad analys' if arr else ('Rapporter hittade men ej verifierade' if pending else 'Ingen aktuell rapport hittad')) if p=='NZD/USD' else ('Aktuella analyser' if arr else 'Ingen aktuell verifierad analys')
  links=''.join('<li><a href="'+esc(a['url'],quote=True)+'">'+esc(a['title'])+'</a><br><small>'+esc(a['bank'])+' | '+esc(a['date'])+'</small></li>' for a in arr)
  cards.append('<section class="card"><h2>'+esc(p)+'</h2><p>'+esc(status)+' ('+str(len(arr))+')</p><ul>'+links+'</ul></section>')
 page='''<!doctype html><html lang="sv"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Forex Bankmonitor v19.3</title><style>body{font:16px system-ui;background:#f3f6fb;color:#152a43;max-width:1150px;margin:auto;padding:25px}header{background:#163353;color:white;border-radius:15px;padding:25px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:15px;margin-top:20px}.card{background:white;border-radius:12px;padding:18px;box-shadow:0 2px 7px #ddd}li{margin:10px 0}a{color:#1766aa}</style><header><h1>Forex Bankmonitor v19.3</h1><p>10 valutapar · '''+str(len(current))+''' aktuella · '''+str(len(historical))+''' historiska · '''+str(len(UNVERIFIED))+''' ej verifierade</p><p>'''+esc(data['updated'])+'''</p></header><main class="grid">'''+''.join(cards)+'''</main><p><a href="latest.json">Fullständig JSON-rapport</a></p></html>'''
 with open('site/index.html','w',encoding='utf-8') as f:f.write(page)
 print('Hybrid v19.3:',len(current),'current;',len(historical),'historical;',len(UNVERIFIED),'unverified')
 print('Performance v19.3:',PERFORMANCE,'total seconds',round(time.monotonic()-start,1))
if __name__=='__main__':main()
