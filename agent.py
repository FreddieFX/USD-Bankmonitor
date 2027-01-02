#!/usr/bin/env python3
"""Forex Bankmonitor v19.7.1. Preserves nine-pair ActionForex and adds recent MUFG focus."""
import os,re,json,time,html,logging,datetime as dt
from urllib.parse import urlparse,urljoin
from io import BytesIO
from collections import Counter
import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader
logging.basicConfig(level=logging.INFO,format='%(levelname)s %(message)s')
TODAY=dt.datetime.now(dt.timezone.utc).date()
PAIRS=['EUR/USD','GBP/USD','USD/JPY','USD/CHF','USD/CAD','AUD/USD','EUR/GBP','EUR/JPY','GBP/JPY']
BANKS={'ING':'think.ing.com','UBS':'ubs.com','Deutsche Bank':'dbresearch.com','SEB':'sebgroup.com','OCBC Bank':'ocbc.com','FXStreet':'fxstreet.com','Barclays':'barclays.com','NatWest':'natwest.com','Lloyds Bank':'lloydsbank.com'}
FOCUS={'RBC':'USD/CAD','Westpac Australia':'AUD/USD','Barclays':'GBP/USD','NatWest':'GBP/USD','Lloyds Bank':'GBP/USD'}
INDEX={}
MUFG_INDEX='https://www.mufgresearch.com/fx/'
S=requests.Session();S.headers.update({'User-Agent':'Mozilla/5.0 (compatible; ForexBankmonitor/19.7.1)'})
CACHE={};ARTICLES={};UNVERIFIED={};PERFORMANCE={};RBC_FORECASTS=[]
def fetch(url,timeout=(3,7)):
 if url in CACHE:return CACHE[url]
 try:
  r=S.get(url,timeout=timeout);r.raise_for_status()
  if len(r.content)>2000000:raise ValueError('oversized')
  CACHE[url]=r;return r
 except Exception as e:
  logging.info('Unavailable %s: %s',url,str(e)[:100]);CACHE[url]=None;return None
def parse_date(text):
 """Restored ActionForex-friendly parsing plus MUFG URL date formats."""
 if not text:return None
 text=str(text)
 for pattern,fmt in (
  (r'\b20\d{2}[-/]\d{1,2}[-/]\d{1,2}\b','%Y-%m-%d'),
  (r'\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+20\d{2}\b','%b %d %Y'),
  (r'\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{2}\b','%b %d %y'),
  (r'\b\d{1,2}[- /](?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*[- /]20\d{2}\b','%d %b %Y'),
  (r'\b\d{1,2}[- /](?:January|February|March|April|May|June|July|August|September|October|November|December)[- /]20\d{2}\b','%d %B %Y'),
 ):
  m=re.search(pattern,text,re.I)
  if not m:continue
  raw=m.group() if fmt=='%Y-%m-%d' else re.sub(r'[,/\-]+',' ',m.group())
  if fmt=='%Y-%m-%d':raw=raw.replace('/','-')
  raw=re.sub(r'\s+',' ',raw).strip()
  for variant in (raw,re.sub(r'\b([A-Za-z]{3})[a-z]+\b',r'\1',raw)):
   try:return dt.datetime.strptime(variant,fmt).date()
   except ValueError:pass
 m=re.search(r'(\d{1,2})[-_](january|february|march|april|may|june|july|august|september|october|november|december)[-_](20\d{2})',text,re.I)
 if m:
  try:return dt.datetime.strptime(' '.join(m.groups()),'%d %B %Y').date()
  except ValueError:pass
 return None
def pairs(text):
 t=text.upper();return [p for p in PAIRS if re.search(r'(?<![A-Z])'+p[:3]+r'\s*[/\-]?\s*'+p[-3:]+r'(?![A-Z])',t)]
def article(url,bank,main_pair=None):
 r=fetch(url)
 if not r:return None,'unavailable'
 if r.content.startswith(b'%PDF'):
  try:body=' '.join(x.extract_text() or '' for x in PdfReader(BytesIO(r.content)).pages[:3])[:16000]
  except Exception:return None,'pdf_unreadable'
  title=body[:120];date=parse_date(body[:1500])
 else:
  soup=BeautifulSoup(r.text,'html.parser');h=soup.find('h1');title=h.get_text(' ',strip=True) if h else (soup.title.get_text(' ',strip=True) if soup.title else '')
  date=None
  for m in soup.find_all('meta'):
   key=(m.get('property') or m.get('name') or '').lower()
   if any(x in key for x in ('published','pubdate','date')):
    date=parse_date(m.get('content',''))
    if date:break
  if not date:
   for t in soup.find_all('time')[:5]:
    date=parse_date(t.get('datetime','')+' '+t.get_text(' ',strip=True))
    if date:break
  for t in soup(['script','style','nav','footer','header']):t.decompose()
  body=soup.get_text(' ',strip=True)[:16000]
  if not date:date=parse_date(title+' '+body[:2000])
 if not date:date=parse_date(title+' '+url)
 found=pairs(title) if bank=='ActionForex' else pairs(title+' '+body[:10000])
 if main_pair:
  if main_pair not in found:return None,'wrong_pair'
  found=[main_pair]
 if not found:return None,'no_pair'
 if not date:return None,'missing_date'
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
  r=S.get('https://api.search.brave.com/res/v1/web/search',params={'q':query,'count':count,'freshness':'pm'},headers={'X-Subscription-Token':key,'Accept':'application/json'},timeout=(2,4));r.raise_for_status();return r.json().get('web',{}).get('results',[])
 except Exception as e:logging.warning('Brave error %s',str(e)[:100]);return []
def actionforex():
 start=time.monotonic();total=Counter();per={}
 for pair in PAIRS:
  slug=pair.replace('/','').lower();index=f'https://www.actionforex.com/category/technical-outlook/{slug}-outlook/'
  r=fetch(index);urls=[];stats=Counter()
  if r:
   for a in BeautifulSoup(r.text,'html.parser').select('a[href]'):
    u=urljoin(index,a['href']);path=urlparse(u).path.lower()
    if urlparse(u).netloc.endswith('actionforex.com') and '/technical-outlook/' in path and slug+'-outlook/' in path and re.search(r'daily (outlook|report)',a.get_text(' ',strip=True)+' '+path,re.I) and u not in urls:urls.append(u)
  else:stats['index_unavailable']+=1
  for u in urls[:5]:
   if stats['accepted']>=2:break
   stats['checked']+=1;a,reason=article(u,'ActionForex',pair)
   if reason:stats[reason]+=1
   elif a['age_days']>10:stats['too_old']+=1
   else:add(a);stats['accepted']+=1
  stats['discovered']=len(urls);per[pair]=dict(stats);total.update(stats)
 PERFORMANCE['ActionForex']={'seconds':round(time.monotonic()-start,1),'checked':total['checked'],'discovered':total['discovered'],'accepted':total['accepted'],'per_pair':per}
def existing_banks():
 for bank,domain in BANKS.items():
  start=time.monotonic();urls=[]
  if bank in INDEX:
   r=fetch(INDEX[bank])
   if r:
    for a in BeautifulSoup(r.text,'html.parser').select('a[href]'):
     u=urljoin(INDEX[bank],a['href'])
     if domain in urlparse(u).netloc and re.search('fx|currency|market|research|weekly|daily|outlook',u+' '+a.get_text(' ',strip=True),re.I) and u not in urls:urls.append(u)
  for x in brave(f'site:{domain} {FOCUS.get(bank,"FX currency")} daily weekly analysis',3):
   u=x.get('url','')
   if domain in urlparse(u).netloc and u not in urls:urls.append(u)
  for u in urls[:8]:
   if bank in ('UBS','FXStreet'):
    UNVERIFIED[u]={'bank':bank,'url':u,'title':u.rsplit('/',1)[-1],'reason':'source_access_not_verified'};continue
   a,reason=article(u,bank)
   if a and (bank not in FOCUS or FOCUS[bank] in a['pairs']):add(a)
   elif reason:UNVERIFIED[u]={'bank':bank,'url':u,'title':u.rsplit('/',1)[-1],'reason':reason}
  PERFORMANCE[bank]={'seconds':round(time.monotonic()-start,1),'discovered':len(urls),'checked':min(8,len(urls))}
def mufg_focus():
 start=time.monotonic();candidates={};reasons=Counter();accepted=[]
 def collect(u,title='',listing_date=None,source='listing'):
  host=urlparse(u).netloc.lower()
  if host not in ('mufgresearch.com','www.mufgresearch.com'):return
  if not re.search(r'fx|jpy|weekly|daily|snapshot|currency',u+' '+title,re.I):return
  key=u.split('?')[0].rstrip('/')
  if key==MUFG_INDEX.rstrip('/'):return
  record=candidates.setdefault(key,{'url':key,'title':title,'date':listing_date,'source':source})
  if listing_date and (not record['date'] or listing_date>record['date']):record['date']=listing_date
 r=fetch(MUFG_INDEX)
 if r:
  soup=BeautifulSoup(r.text,'html.parser')
  for a in soup.select('a[href]'):
   u=urljoin(MUFG_INDEX,a['href']);context=a.parent.get_text(' ',strip=True)[:250] if a.parent else ''
   collect(u,a.get_text(' ',strip=True),parse_date(context) or parse_date(u),'listing')
 for q in ('site:mufgresearch.com/fx/ "FX Daily Snapshot"','site:mufgresearch.com/fx/ "JPY Weekly"','site:mufgresearch.com/fx/ "FX Weekly"'):
  for hit in brave(q,8):collect(hit.get('url',''),hit.get('title',''),parse_date(hit.get('title','')) or parse_date(hit.get('url','')),'brave')
 # Prefer dated recent URLs/listing items; unknown dates are inspected after dated candidates.
 ranked=sorted(candidates.values(),key=lambda x:(x['date'] or dt.date.min,x['source']=='listing'),reverse=True)
 checked=0
 for x in ranked[:18]:
  u=x['url'];checked+=1;a,reason=article(u,'MUFG')
  if reason:
   reasons[reason]+=1;logging.info('MUFG REJECT %s %s',reason,u)
   UNVERIFIED[u]={'bank':'MUFG','url':u,'title':x['title'] or u.rsplit('/',1)[-1],'reason':reason}
   continue
  targeted=[p for p in a['pairs'] if p in ('USD/JPY','EUR/JPY')]
  if not targeted:
   reasons['not_target_pair']+=1;logging.info('MUFG REJECT not_target_pair %s',u);continue
  a['pairs']=targeted
  a['category']='Weekly' if re.search('weekly|week ahead',a['title']+' '+u,re.I) else 'Daily'
  add(a);accepted.append(a)
  logging.info('MUFG ACCEPT %s %s %s',a['date'],','.join(targeted),u)
 latest=max((a['date'] for a in accepted),default=None)
 current=sum(a['age_days']<=10 for a in accepted)
 PERFORMANCE['MUFG']={'seconds':round(time.monotonic()-start,1),'discovered':len(candidates),'checked':checked,'accepted':len(accepted),'current':current,'historical':len(accepted)-current,'latest_verified_date':latest,'rejections':dict(reasons)}
 logging.info('MUFG latest_verified_date=%s current=%d historical=%d',latest,current,len(accepted)-current)
def rbc_westpac_focus():
 """Date-prioritized RBC USD/CAD and Westpac Australia AUD/USD collection."""
 sources={
  'RBC':{'domain':'rbc.com','pair':'USD/CAD','index':'https://www.rbc.com/economics/','queries':['site:rbc.com/economics/ USD/CAD currency outlook','site:rbc.com/economics/ Canadian dollar US dollar FX forecast']},
  'Westpac Australia':{'domain':'westpaciq.com.au','pair':'AUD/USD','index':'https://www.westpaciq.com.au/economics','queries':['site:westpaciq.com.au/economics/ AUD/USD FX outlook','site:westpaciq.com.au/economics/ Australian dollar US dollar markets','site:library.westpaciq.com.au AUD/USD Westpac economics']}
 }
 for bank,cfg in sources.items():
  start=time.monotonic();found={};rejected=Counter();accepted=[]
  def collect(u,title='',date=None,source='index'):
   if not u or not u.startswith('https://'):return
   host=urlparse(u).netloc.lower()
   if bank=='RBC':valid=host=='rbc.com' or host.endswith('.rbc.com')
   else:valid=host=='westpaciq.com.au' or host.endswith('.westpaciq.com.au')
   if not valid:return
   if not re.search(r'economics|currency|market|fx|outlook|financial|forecast|aud|cad',u+' '+title,re.I):return
   u=u.split('#')[0];key=u.split('?')[0].rstrip('/')
   if key==cfg['index'].rstrip('/'):return
   date=date or parse_date(title) or parse_date(u)
   rec=found.setdefault(key,{'url':u,'title':title,'date':date,'source':source})
   if date and (not rec['date'] or date>rec['date']):rec['date']=date
  r=fetch(cfg['index'],timeout=(2,5))
  if r:
   soup=BeautifulSoup(r.text,'html.parser')
   for a in soup.select('a[href]'):
    u=urljoin(cfg['index'],a['href'])
    context=a.parent.get_text(' ',strip=True)[:250] if a.parent else ''
    collect(u,a.get_text(' ',strip=True),parse_date(context),'index')
  else:rejected['index_unavailable']+=1
  for query in cfg['queries']:
   for hit in brave(query,8):collect(hit.get('url',''),hit.get('title',''),parse_date(hit.get('title','')),'brave')
  ranked=sorted(found.values(),key=lambda x:(x['date'] or dt.date.min,x['source']=='index'),reverse=True)
  for item in ranked[:12]:
   u=item['url'];a,reason=article(u,bank)
   if reason:
    rejected[reason]+=1
    UNVERIFIED[u]={'bank':bank,'url':u,'title':item['title'][:180] or u.rsplit('/',1)[-1],'reason':reason}
    logging.info('%s REJECT %s %s',bank,reason,u)
    continue
   if cfg['pair'] not in a['pairs']:
    rejected['not_target_pair']+=1;logging.info('%s REJECT not_target_pair %s',bank,u);continue
   # Require target pair explicitly in article title or body, not only general AUD/CAD macro discussion.
   a['pairs']=[cfg['pair']]
   add(a);accepted.append(a)
   logging.info('%s ACCEPT %s %s',bank,a['date'],u)
  current=sum(a['age_days']<=10 for a in accepted)
  PERFORMANCE[bank]={'seconds':round(time.monotonic()-start,1),'discovered':len(found),'checked':min(12,len(ranked)),'accepted':len(accepted),'current':current,'historical':len(accepted)-current,'latest_verified_date':max((a['date'] for a in accepted),default=None),'rejections':dict(rejected)}
  logging.info('%s current=%s historical=%s latest_verified_date=%s',bank,current,len(accepted)-current,PERFORMANCE[bank]['latest_verified_date'])

def rbc_sources_and_forecasts():
 """Read RBC primary sources; store numerical forecasts separately from analyses."""
 start=time.monotonic();stats=Counter()
 roots=[
  ('RBC Economics','https://www.rbc.com/en/economics/monthly-forecast-update/'),
  ('RBC GAM','https://www.rbcgam.com/en/ca/insights/'),
  ('RBC Wealth Management','https://www.rbcwealthmanagement.com/en-us/market-commentary')]
 direct=[
  ('RBC Financial Markets','https://rbc.com/economics/economic-reports/pdf/financial-markets/rates.pdf','market_statistics'),
  ('RBC Global Insight Weekly','https://www.rbcwealthmanagement.com/assets/wp-content/uploads/documents/insights/global-insight-weekly.pdf','weekly_analysis')]
 candidates=[]
 for label,root in roots:
  r=fetch(root,timeout=(2,5))
  if not r:stats['index_unavailable']+=1;continue
  soup=BeautifulSoup(r.text,'html.parser')
  for a in soup.select('a[href]'):
   title=a.get_text(' ',strip=True);u=urljoin(root,a['href']);host=urlparse(u).netloc.lower()
   if not (host.endswith('rbc.com') or host.endswith('rbcgam.com') or host.endswith('rbcwealthmanagement.com')):continue
   if re.search('monthly forecast|forecast update|macromemo|global insight weekly|key fx|financial markets daily',title+' '+u,re.I):
    candidates.append((label,u,'monthly_forecast' if re.search('monthly forecast|forecast update',title+' '+u,re.I) else 'weekly_analysis'))
 for label,u,kind in direct:candidates.append((label,u,kind))
 for query in ('site:rbc.com/en/economics/financial-markets-monthly/ "Monthly Forecast Update"','site:rbcgam.com/en/ca/article/ "MacroMemo" Canadian dollar','site:rbcwealthmanagement.com "Global Insight Weekly"'):
  for x in brave(query,5):
   u=x.get('url','');host=urlparse(u).netloc.lower()
   if host.endswith('rbc.com') or host.endswith('rbcgam.com') or host.endswith('rbcwealthmanagement.com'):
    candidates.append(('RBC',u,'monthly_forecast' if 'forecast' in u.lower() else 'weekly_analysis'))
 seen=set();unique=[]
 for item in candidates:
  key=item[1].split('?')[0].rstrip('/')
  if key not in seen:seen.add(key);unique.append(item)
 stats['discovered']=len(unique)
 for label,u,kind in unique[:16]:
  stats['checked']+=1;r=fetch(u,timeout=(2,5))
  if not r:stats['unavailable']+=1;continue
  if r.content.startswith(b'%PDF'):
   try:pages=[p.extract_text() or '' for p in PdfReader(BytesIO(r.content)).pages[:5]]
   except Exception:stats['pdf_unreadable']+=1;continue
   text='\n'.join(pages);title=pages[0][:150]
  else:
   soup=BeautifulSoup(r.text,'html.parser');h=soup.find('h1')
   title=h.get_text(' ',strip=True) if h else (soup.title.get_text(' ',strip=True) if soup.title else u)
   for tag in soup(['script','style','nav','footer']):tag.decompose()
   text=soup.get_text(' ',strip=True)[:25000]
  date=None
  if not r.content.startswith(b'%PDF'):
   for meta in soup.find_all('meta'):
    name=(meta.get('property') or meta.get('name') or '').lower()
    if any(k in name for k in ('published','pubdate','date')):
     date=parse_date(meta.get('content',''))
     if date:break
  date=date or parse_date(title+' '+text[:1500]) or parse_date(u)
  if not date:stats['missing_date']+=1;continue
  age=(TODAY-date).days
  if age<0:stats['future_date']+=1;continue
  if kind in ('monthly_forecast','market_statistics'):
   # Do not infer quarterly values from unrelated figures or macro tables.
   # Only capture explicit USD/CAD row data with numeric cells; otherwise retain source link.
   values=[]
   for line in text.splitlines():
    if re.search(r'\bUSD\s*[/\-]\s*CAD\b|\bUSD\s+per\s+CAD\b',line,re.I):
     nums=re.findall(r'(?<!\d)(?:0\.\d{3,4}|1\.\d{2,4})(?!\d)',line)
     if nums:
      values=nums[:8];break
   RBC_FORECASTS.append({'bank':label,'title':title[:180],'url':u,'date':date.isoformat(),'age_days':age,'type':'statistics' if kind=='market_statistics' else 'quarterly_forecast','values':values,'value_status':'extracted_unlabelled_verify_original' if values else 'see_original_report'})
   stats['forecasts']+=1
  else:
   if age>30:stats['too_old']+=1;continue
   if not re.search(r'USD\s*[/\-]\s*CAD|USD\s+against\s+(?:the\s+)?CAD|Canadian dollar.{0,70}(?:U\.S\. dollar|US dollar)',text,re.I|re.S):
    stats['no_usdcad_analysis']+=1;continue
   a={'bank':label,'title':title[:180],'url':u,'date':date.isoformat(),'pairs':['USD/CAD'],'category':'Weekly','age_days':age}
   add(a);stats['accepted_analyses']+=1
 PERFORMANCE['RBC publications']={'seconds':round(time.monotonic()-start,1),**dict(stats)}

def forecast_html():
 esc=html.escape
 if not RBC_FORECASTS:return '<p>Inga verifierade RBC-sifferprognoser hittades vid denna körning.</p>'
 cards=[]
 for f in sorted(RBC_FORECASTS,key=lambda a:a['date'],reverse=True):
  note='Värden finns i originalrapporten; ingen säker kvartalstolkning kunde göras.'
  if f['values']:note='Möjliga kursvärden i rapporten (kvartal ej verifierade): '+', '.join(f['values'])
  cards.append('<li><a href="'+esc(f['url'],quote=True)+'">'+esc(f['title'])+'</a> | '+esc(f['date'])+' | '+esc(f['type'])+'<br><small>'+esc(note)+'</small></li>')
 return '<ul>'+''.join(cards)+'</ul>'

def main():
 start=time.monotonic();actionforex();existing_banks();mufg_focus();rbc_westpac_focus();rbc_sources_and_forecasts()
 current=sorted((a for a in ARTICLES.values() if a['age_days']<=10),key=lambda a:a['date'],reverse=True)
 historical=sorted((a for a in ARTICLES.values() if a['age_days']>10),key=lambda a:a['date'],reverse=True)
 data={'updated':dt.datetime.now(dt.timezone.utc).isoformat(),'watchlist':PAIRS,'current':current,'historical':historical,'unverified':list(UNVERIFIED.values()),'performance':PERFORMANCE,'rbc_forecasts':RBC_FORECASTS}
 os.makedirs('site',exist_ok=True)
 with open('site/latest.json','w',encoding='utf-8') as f:json.dump(data,f,ensure_ascii=False,indent=2)
 esc=html.escape;cards=[]
 for p in PAIRS:
  arr=[a for a in current if p in a['pairs']]
  links=''.join('<li><a href="'+esc(a['url'],quote=True)+'">'+esc(a['title'])+'</a><br><small>'+esc(a['bank'])+' | '+esc(a['date'])+'</small></li>' for a in arr)
  cards.append('<section class="card"><h2>'+esc(p)+'</h2><p>'+('Aktuella analyser' if arr else 'Ingen aktuell verifierad analys')+' ('+str(len(arr))+')</p><ul>'+links+'</ul></section>')
 page='<!doctype html><html lang="sv"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Forex Bankmonitor v19.7.1</title><style>body{font:16px system-ui;background:#f3f6fb;color:#152a43;max-width:1150px;margin:auto;padding:25px}header{background:#163353;color:white;border-radius:15px;padding:25px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:15px;margin-top:20px}.card{background:white;border-radius:12px;padding:18px;box-shadow:0 2px 7px #ddd}li{margin:10px 0}a{color:#1766aa}</style><header><h1>Forex Bankmonitor v19.7.1</h1><p>9 valutapar · '+str(len(current))+' aktuella · '+str(len(historical))+' historiska · '+str(len(UNVERIFIED))+' ej verifierade</p><p>'+esc(data['updated'])+'</p></header><main class="grid">'+''.join(cards)+'</main><section class="card"><h2>RBC USD/CAD: sifferprognoser och marknadsstatistik</h2><p>Separat från verifierade analyser. Kvartalsvärden visas bara om de kan verifieras i originalrapporten.</p>'+forecast_html()+'</section><p><a href="latest.json">Fullständig JSON-rapport</a></p></html>'
 with open('site/index.html','w',encoding='utf-8') as f:f.write(page)
 print('Hybrid v19.7.1:',len(current),'current;',len(historical),'historical;',len(UNVERIFIED),'unverified')
 print('Performance v19.7.1:',PERFORMANCE,'total seconds',round(time.monotonic()-start,1))
if __name__=='__main__':main()
