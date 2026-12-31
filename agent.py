"""Forex Bankmonitor v6: official sources with explicit fallback diagnostics."""
import os,re,json,html,logging,smtplib
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.parse import urljoin,urlparse
from email.message import EmailMessage
import requests
from bs4 import BeautifulSoup
logging.basicConfig(level=logging.INFO,format='%(levelname)s %(message)s')
NOW=datetime.now(ZoneInfo('Europe/Stockholm'))
C=['EUR','GBP','AUD','NZD','USD','CAD','CHF','JPY']
WATCH=[a+'/'+b for i,a in enumerate(C) for b in C[i+1:]]+['USD/SEK','EUR/SEK','DXY']
CONFIG={
'ING':{'indexes':['https://think.ing.com/articles/'],'host':'think.ing.com','paths':['/articles/fx-daily-','/articles/fx-outlook-']},
'UBS':{'indexes':['https://www.ubs.com/global/en/wealthmanagement/insights/fx-report.html'],'host':'ubs.com','paths':['/marketnews/article.','/house-view/daily/']},
'Deutsche Bank':{'indexes':['https://www.dbresearch.de/servlet/reweb2.ReWEB?rwsite=IE-PROD&rwnode=IE-PROD$RI_MAC'],'host':'dbresearch.de','paths':['.xhtml','/prod/']},
'SEB':{'indexes':['https://research.sebgroup.com/macro-ficc/reports?reportType=%C3%96gat'],'host':'research.sebgroup.com','paths':['/pdf/attachments/']}}
BACKUPS={
'UBS':['https://www.ubs.com/global/en/wealthmanagement/insights/marketnews/article.4025276.html','https://www.ubs.com/global/en/wealthmanagement/insights/chief-investment-office/house-view/daily/2026/latest-14082026.html'],
'Deutsche Bank':['https://www.dbresearch.com/PROD/IE-PROD/PROD0000000000659913.xhtml'],
'SEB':['https://research.sebgroup.com/pdf/attachments/6Co6qY1vZE0bakd6WJG7y8JILZmq4q0LTugyyvVIIREB.pdf']}
KEY=re.compile(r'\b(fx|forex|foreign exchange|currenc(?:y|ies)|valuta\w*|dollar|usd|eur|yen|krona|sterling|franc)\b',re.I)
SESSION=requests.Session();SESSION.headers.update({'User-Agent':'Mozilla/5.0 (compatible; ForexBankmonitor/6.0)'})
def allowed(url,bank):
    host=(urlparse(url).hostname or '').lower()
    domains={'ING':['think.ing.com'],'UBS':['ubs.com'],'Deutsche Bank':['dbresearch.de','dbresearch.com'],'SEB':['research.sebgroup.com']}[bank]
    return any(host==d or host.endswith('.'+d) for d in domains)
def get(url):
    try:
        r=SESSION.get(url,timeout=20);r.raise_for_status()
        return r
    except requests.RequestException as exc:
        logging.warning('FETCH_FAILED %s %s',url,str(exc)[:160]);return None
def dated(soup):
    vals=[]
    for sel,attr in [('meta[property="article:published_time"]','content'),('meta[name="date"]','content'),('meta[name="datePublished"]','content'),('time[datetime]','datetime')]:
        vals.extend(x.get(attr,'') for x in soup.select(sel))
    for node in soup.select('script[type="application/ld+json"]'):
        try:
            obj=json.loads(node.get_text());stack=obj if isinstance(obj,list) else [obj]
            for item in stack:
                if isinstance(item,dict):vals.append(item.get('datePublished',''))
        except (ValueError,TypeError):pass
    for val in vals:
        try:
            dt=datetime.fromisoformat(str(val).strip().replace('Z','+00:00'))
            if dt.tzinfo is None:dt=dt.replace(tzinfo=ZoneInfo('UTC'))
            if NOW-timedelta(days=90)<=dt.astimezone(NOW.tzinfo)<=NOW+timedelta(days=1):return dt.date().isoformat()
        except (ValueError,TypeError):pass
    return None
def pairs(text):
    text=text.upper();out=[]
    for p in WATCH:
        if p=='DXY':ok=bool(re.search(r'\bDXY\b|DOLLAR INDEX',text))
        else:ok=bool(re.search(r'(?<![A-Z])'+re.escape(p).replace('/',r'\s*/?\s*')+r'(?![A-Z])',text))
        if ok:out.append(p)
    return out
def article(bank,url,title_hint=''):
    if not allowed(url,bank):return None,'untrusted domain'
    r=get(url)
    if r is None:return None,'HTTP/network failure'
    if 'pdf' in r.headers.get('Content-Type','').lower() or urlparse(url).path.lower().endswith('.pdf'):
        return None,'PDF requires verified publication date and parser; not counted'
    if 'html' not in r.headers.get('Content-Type','').lower():return None,'not HTML'
    soup=BeautifulSoup(r.text[:900000],'html.parser')
    title=(soup.select_one('h1') or soup.title)
    title=title.get_text(' ',strip=True) if title else title_hint
    description=soup.select_one('meta[name="description"]') or soup.select_one('meta[property="og:description"]')
    summary=(description.get('content','') if description else '')[:350]
    body=soup.get_text(' ',strip=True)[:4000]
    if not KEY.search(title+' '+summary+' '+body):return None,'not FX'
    date=dated(soup)
    if not date:return None,'missing or stale date'
    return {'bank':bank,'title':title,'url':url,'date':date,'summary':summary,'pairs':pairs(title+' '+summary)},None
def collect(bank,cfg):
    found=[];seen=set();issues=[];candidate=[]
    for index in cfg['indexes']:
        r=get(index)
        if r is None:issues.append('index unavailable');continue
        soup=BeautifulSoup(r.text[:900000],'html.parser')
        for a in soup.select('a[href]'):
            link=urljoin(index,a['href']).split('#')[0]
            label=a.get_text(' ',strip=True)
            if link in seen or not allowed(link,bank):continue
            seen.add(link)
            path=urlparse(link).path.lower()
            if any(p in path for p in cfg['paths']) and (bank!='Deutsche Bank' or KEY.search(label)):
                candidate.append((link,label))
    # Try index candidates first. If none pass, try independently verified publisher URLs.
    for link,label in candidate[:12]:
        item,error=article(bank,link,label)
        if item:found.append(item)
        elif error:issues.append(error)
    if not found:
        for link in BACKUPS.get(bank,[]):
            if link in seen:continue
            item,error=article(bank,link)
            if item:found.append(item)
            elif error:issues.append('backup: '+error)
    unique={x['url']:x for x in found}
    status=f'{len(unique)} aktuella daterade FX-artiklar; '+(', '.join(dict.fromkeys(issues)) if issues else 'OK')
    return list(unique.values()),status
rows=[];status={}
for bank,cfg in CONFIG.items():
    items,state=collect(bank,cfg);rows.extend(items);status[bank]=state
    logging.info('%s: %s',bank,state)
site=Path('site');site.mkdir(exist_ok=True)
css='body{font:16px system-ui;max-width:960px;margin:auto;padding:24px;background:#f5f7fa;color:#203044}section{background:white;border-radius:12px;padding:18px;margin:16px 0}article{border-top:1px solid #ddd;padding:12px 0}small{color:#555}'
parts=['<!doctype html><html lang="sv"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Forex Bankmonitor</title><style>'+css+'</style><h1>Forex Bankmonitor v6</h1><p>Uppdaterad '+html.escape(NOW.strftime('%Y-%m-%d %H:%M'))+'</p><p>28 G8-korsningar, USD/SEK, EUR/SEK och DXY. Endast daterade bankartiklar, inga påhittade prognoser.</p>']
for bank in CONFIG:
    parts.append('<section><h2>'+html.escape(bank)+'</h2><p>'+html.escape(status[bank])+'</p>')
    for item in rows:
        if item['bank']!=bank:continue
        parts.append('<article><a href="'+html.escape(item['url'],quote=True)+'">'+html.escape(item['title'])+'</a><p>'+html.escape(item['summary'])+'</p><small>'+item['date']+' | '+html.escape(', '.join(item['pairs']) or 'Inget specifikt par identifierat')+'</small></article>')
    parts.append('</section>')
parts.append('<p>Tomt bankavsnitt betyder att ingen aktuell artikel kunde verifieras, inte att banken saknar analyser.</p></html>')
(site/'index.html').write_text('\n'.join(parts),encoding='utf-8')
(site/'latest.json').write_text(json.dumps({'updated':NOW.isoformat(),'items':rows,'status':status},ensure_ascii=False,indent=2),encoding='utf-8')
manual=os.getenv('GITHUB_EVENT_NAME')=='workflow_dispatch'
if (manual or (NOW.weekday()<5 and NOW.hour==8)) and all(os.getenv(k) for k in ['SMTP_HOST','SMTP_USER','SMTP_PASSWORD','SMTP_FROM','REPORT_TO']):
    msg=EmailMessage();msg['From']=os.environ['SMTP_FROM'];msg['To']=os.environ['REPORT_TO'];msg['Subject']='Forex Bankmonitor '+NOW.strftime('%Y-%m-%d')
    lines=['Aktuella daterade FX-artiklar från bankernas egna webbplatser.','']
    for bank in CONFIG:
        lines.append(bank+': '+status[bank])
        for item in rows:
            if item['bank']==bank:lines.extend([item['date']+' '+item['title'],item['url']])
        lines.append('')
    msg.set_content('\n'.join(lines))
    with smtplib.SMTP(os.environ['SMTP_HOST'],int(os.getenv('SMTP_PORT','587')),timeout=30) as smtp:
        smtp.starttls();smtp.login(os.environ['SMTP_USER'],os.environ['SMTP_PASSWORD']);smtp.send_message(msg)
print('Direct source monitor:',len(rows),'articles',status)
