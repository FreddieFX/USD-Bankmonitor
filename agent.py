"""Forex Bankmonitor: direct publisher discovery, no Bing RSS. GitHub Actions compatible."""
import os, re, json, html, smtplib, logging
from pathlib import Path
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from urllib.parse import urljoin, urlparse
from email.message import EmailMessage
import requests
from bs4 import BeautifulSoup

logging.basicConfig(level=logging.INFO,format='%(levelname)s %(message)s')
NOW=datetime.now(ZoneInfo('Europe/Stockholm'))
CCYS=['EUR','GBP','AUD','NZD','USD','CAD','CHF','JPY']
PAIRS=[a+'/'+b for i,a in enumerate(CCYS) for b in CCYS[i+1:]]
WATCH=PAIRS+['USD/SEK','EUR/SEK','DXY']
SOURCES={
 'ING': {'index':'https://think.ing.com/articles/', 'host':'think.ing.com'},
 'UBS': {'index':'https://www.ubs.com/global/en/wealthmanagement/insights/fx-report.html','host':'ubs.com'},
 'Deutsche Bank': {'index':'https://www.dbresearch.de/servlet/reweb2.ReWEB?rwsite=IE-PROD&rwnode=IE-PROD$RI_MAC','host':'dbresearch.de'},
 'SEB': {'index':'https://research.sebgroup.com/macro-ficc/reports?reportType=%C3%96gat','host':'research.sebgroup.com'}
}
SESSION=requests.Session()
SESSION.headers.update({'User-Agent':'Mozilla/5.0 (compatible; personal FX research monitor)'})
KEYWORDS=re.compile(r'\b(fx daily|fx outlook|forex|foreign exchange|currenc(?:y|ies)|valuta(?:prognos|marknad|analys)|dollar|usd|eur/usd|usd/jpy|ö gat)\b',re.I)

def host_allowed(url,expected):
    h=(urlparse(url).hostname or '').lower()
    return h==expected or h.endswith('.'+expected)

def fetch(url):
    try:
        r=SESSION.get(url,timeout=18)
        r.raise_for_status()
        if 'text/html' not in r.headers.get('Content-Type','').lower():return None
        return BeautifulSoup(r.text[:800000],'html.parser')
    except requests.RequestException as e:
        logging.warning('Source unavailable %s (%s)',url,type(e).__name__)
        return None

def date_of(soup):
    candidates=[]
    for sel,attr in [('meta[property="article:published_time"]','content'),('meta[name="date"]','content'),
                     ('meta[itemprop="datePublished"]','content'),('time[datetime]','datetime')]:
        t=soup.select_one(sel)
        if t and t.get(attr):candidates.append(t[attr])
    for t in soup.select('script[type="application/ld+json"]')[:8]:
        try:
            obj=json.loads(t.get_text())
            nodes=obj if isinstance(obj,list) else [obj]
            for n in nodes:
                if isinstance(n,dict):candidates.append(n.get('datePublished'))
        except (ValueError,TypeError):pass
    for raw in candidates:
        if not raw:continue
        try:
            dt=datetime.fromisoformat(str(raw).strip().replace('Z','+00:00'))
            if dt.tzinfo is None:dt=dt.replace(tzinfo=ZoneInfo('UTC'))
            dt=dt.astimezone(ZoneInfo('Europe/Stockholm'))
            if NOW-timedelta(days=90)<=dt<=NOW+timedelta(days=1):return dt.strftime('%Y-%m-%d')
        except ValueError:pass
    # Dates absent: explicitly leave undated, never pretend current.
    return None

def pairs_in(text):
    upper=text.upper()
    found=[]
    for pair in WATCH:
        if pair=='DXY':
            if re.search(r'\bDXY\b|dollar index',text,re.I):found.append(pair)
        elif re.search(r'(?<![A-Z])'+re.escape(pair).replace('/',r'\s*/?\s*')+r'(?![A-Z])',upper):found.append(pair)
    return found

def discover(bank,config):
    soup=fetch(config['index'])
    if soup is None:return [],('SEB Research kunde inte hämtas; kan kräva kundåtkomst' if bank=='SEB' else 'Källsidan kunde inte hämtas')
    if bank=='UBS':
        # A directly published, dated UBS FX analysis. Do not treat an undated index as new research.
        link='https://www.ubs.com/global/en/wealthmanagement/insights/marketnews/article.4025276.html'
        article=fetch(link)
        if article is None:return [],'Valutasidan tillgänglig; daterad UBS-artikel kunde inte hämtas'
        date=date_of(article)
        if not date:return [],'UBS-artikel hittad men inget aktuellt publiceringsdatum verifierat'
        title=(article.title.get_text(' ',strip=True) if article.title else 'UBS currency opportunities')
        desc=article.select_one('meta[name="description"]') or article.select_one('meta[property="og:description"]')
        summary=(desc.get('content','') if desc else '')[:350]
        return [{'bank':bank,'title':title,'url':link,'date':date,'summary':summary,'pairs':pairs_in(title+' '+summary)}], '1 daterad UBS-valutaartikel verifierad'
    candidates=[];seen=set()
    for a in soup.select('a[href]'):
        link=urljoin(config['index'],a['href']).split('#')[0]
        title=a.get_text(' ',strip=True)
        if not host_allowed(link,config['host']) or not title or link in seen:continue
        seen.add(link)
        path=urlparse(link).path.lower()
        if bank=='ING':
            relevant=('/articles/fx-daily-' in path or '/articles/fx-outlook-' in path)
        elif bank=='UBS':
            relevant=('house-view/daily/' in path and ('dollar' in title.lower() or 'currenc' in title.lower() or 'fx' in title.lower()))
        elif bank=='Deutsche Bank':
            relevant=bool(KEYWORDS.search(title)) and ('.xhtml' in path or '/prod/' in path)
        else:
            relevant=('ögat' in title.lower() or 'ogat' in title.lower() or 'valuta' in title.lower()) and link!=config['index']
        if relevant:candidates.append((title,link))
    rows=[]
    for title,link in candidates[:8]:
        article=fetch(link)
        if article is None:continue
        text=article.get_text(' ',strip=True)
        if not KEYWORDS.search(title+' '+text[:1500]):continue
        date=date_of(article)
        if not date:continue
        desc=article.select_one('meta[name="description"]') or article.select_one('meta[property="og:description"]')
        summary=(desc.get('content','') if desc else '')[:350]
        rows.append({'bank':bank,'title':title,'url':link,'date':date,'summary':summary,'pairs':pairs_in(title+' '+summary)})
    return rows,('Hittade %d länkar, %d aktuella daterade FX-artiklar'%(len(candidates),len(rows)))

rows=[];status={}
for bank,cfg in SOURCES.items():
    found,stat=discover(bank,cfg);rows.extend(found);status[bank]=stat
    logging.info('%s: %s',bank,stat)
site=Path('site');site.mkdir(exist_ok=True)
parts=['<!doctype html><html lang="sv"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Forex Bankmonitor</title><style>body{font:16px system-ui;line-height:1.5;max-width:900px;margin:auto;padding:20px;background:#f5f7fa;color:#1c2c45}section{background:white;border-radius:12px;padding:20px;margin:16px 0}a{color:#0754a3}article{padding:10px 0;border-top:1px solid #ddd}small{color:#4b5563}</style><h1>Forex Bankmonitor</h1><p>Uppdaterad '+html.escape(NOW.strftime('%Y-%m-%d %H:%M %Z'))+'</p><p>Bevakar 28 G8-korsningar, USD/SEK, EUR/SEK och DXY. Endast verifierat daterade FX-artiklar visas. Inga automatiskt påhittade bankprognoser.</p>']
for bank in SOURCES:
    parts.append('<section><h2>'+html.escape(bank)+'</h2><small>'+html.escape(status[bank])+'</small>')
    for x in rows:
        if x['bank']!=bank:continue
        parts.append('<article><a href="'+html.escape(x['url'],quote=True)+'">'+html.escape(x['title'])+'</a><p>'+html.escape(x['summary'])+'</p><small>'+x['date']+' | '+html.escape(', '.join(x['pairs']) or 'Inget specifikt par identifierat')+'</small></article>')
    parts.append('</section>')
parts.append('<p>Tomt bankavsnitt betyder att inga daterade FX-artiklar kunde verifieras, inte att banken saknar analyser.</p>')
(site/'index.html').write_text('\n'.join(parts),encoding='utf-8')
(site/'latest.json').write_text(json.dumps({'updated':NOW.isoformat(),'items':rows,'status':status},ensure_ascii=False,indent=2),encoding='utf-8')
manual=os.getenv('GITHUB_EVENT_NAME')=='workflow_dispatch'
if (manual or (NOW.weekday()<5 and NOW.hour==8)) and all(os.getenv(k) for k in ['SMTP_HOST','SMTP_USER','SMTP_PASSWORD','SMTP_FROM','REPORT_TO']):
    msg=EmailMessage();msg['From']=os.environ['SMTP_FROM'];msg['To']=os.environ['REPORT_TO'];msg['Subject']='Forex Bankmonitor '+NOW.strftime('%Y-%m-%d')
    lines=['Verifierade FX-artiklar från bankernas egna webbplatser.','']
    for bank in SOURCES:
        lines.append(bank+': '+status[bank])
        for x in rows:
            if x['bank']==bank:lines.extend([x['date']+' '+x['title'],x['url']])
        lines.append('')
    msg.set_content('\n'.join(lines))
    with smtplib.SMTP(os.environ['SMTP_HOST'],int(os.getenv('SMTP_PORT','587')),timeout=30) as smtp:
        smtp.starttls();smtp.login(os.environ['SMTP_USER'],os.environ['SMTP_PASSWORD']);smtp.send_message(msg)
print('Direct source monitor:',len(rows),'articles',status)
