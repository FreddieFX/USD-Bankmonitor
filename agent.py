import os, html, json, smtplib, requests, feedparser
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from urllib.parse import quote
from email.message import EmailMessage
from bs4 import BeautifulSoup

now=datetime.now(ZoneInfo('Europe/Stockholm'))
banks={'ING':'site:think.ing.com/articles/ "FX Daily" USD','UBS':'site:ubs.com "CIO" "dollar" currency','Deutsche Bank':'site:equityview.research.db.com FX dollar','SEB':'site:research.sebgroup.com "Week Ahead" USD'}
rows=[]
for bank,query in banks.items():
    try:
        r=requests.get('https://www.bing.com/search?format=rss&q='+quote(query),timeout=20,headers={'User-Agent':'Mozilla/5.0'});r.raise_for_status()
        feed=feedparser.parse(r.content)
        for entry in feed.entries[:4]:
            title=entry.get('title',''); url=entry.get('link',''); summary=BeautifulSoup(entry.get('summary',''),'html.parser').get_text(' ',strip=True)
            if not url.startswith('https://'): continue
            rows.append(dict(bank=bank,title=title,url=url,summary=summary[:400],date=entry.get('published','Ej verifierat')))
    except Exception as e: print(bank,'unavailable:',e)
site=Path('site');site.mkdir(exist_ok=True)
parts=['<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>USD Bankmonitor</title><style>body{font:16px system-ui;max-width:850px;margin:auto;padding:20px;line-height:1.6;background:#f5f7fa;color:#17233a}section{background:white;padding:20px;margin:18px 0;border-radius:12px}a{color:#0756a4}article{border-top:1px solid #ddd;padding:10px 0}</style><h1>USD Bankmonitor</h1><p>Senaste körning: '+now.strftime('%Y-%m-%d %H:%M %Z')+'</p><p>Bevakning: DXY, EUR/USD, USD/SEK, USD/JPY. Källträffar är inte verifierade aktuella bankprognoser. Läs alltid originalrapporten.</p>']
for bank in banks:
    parts.append('<section><h2>'+html.escape(bank)+'</h2>')
    for x in [x for x in rows if x['bank']==bank]:
        parts.append('<article><a href="'+html.escape(x['url'],quote=True)+'">'+html.escape(x['title'])+'</a><p>'+html.escape(x['summary'])+'</p><small>Datum: '+html.escape(x['date'])+'</small></article>')
    if not any(x['bank']==bank for x in rows):parts.append('<p>Inga sökträffar hittades.</p>')
    parts.append('</section>')
parts.append('<p>Inga automatiska handelsrekommendationer. Ingen konsensus beräknas utan verifierade, daterade bankanalyser.</p>')
(site/'index.html').write_text('\n'.join(parts),encoding='utf-8')
(site/'latest.json').write_text(json.dumps({'updated':now.isoformat(),'items':rows},ensure_ascii=False,indent=2),encoding='utf-8')
if (now.weekday()<5 and now.hour==8 or os.getenv('GITHUB_EVENT_NAME')=='workflow_dispatch') and all(os.getenv(k) for k in ['SMTP_HOST','SMTP_USER','SMTP_PASSWORD','SMTP_FROM','REPORT_TO']):
    m=EmailMessage();m['From']=os.environ['SMTP_FROM'];m['To']=os.environ['REPORT_TO'];m['Subject']=('Veckorapport' if now.weekday()==0 else 'Daglig rapport')+' USD '+now.strftime('%Y-%m-%d')
    m.set_content('USD bankmonitor: DXY, EUR/USD, USD/SEK, USD/JPY\n\n'+'\n'.join(x['bank']+': '+x['title']+'\n'+x['url'] for x in rows)+'\n\nObservera att sökträffar inte är verifierade aktuella prognoser.')
    with smtplib.SMTP(os.environ['SMTP_HOST'],int(os.getenv('SMTP_PORT','587')),timeout=30) as smtp:
        smtp.starttls();smtp.login(os.environ['SMTP_USER'],os.environ['SMTP_PASSWORD']);smtp.send_message(m)
print('Saved',len(rows),'links')
