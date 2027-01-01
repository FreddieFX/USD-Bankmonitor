"""Forex Bankmonitor: HTML + text daily email from site/latest.json. No AI."""
import os,json,html,smtplib
from pathlib import Path
from datetime import datetime
from email.message import EmailMessage

REPORT=Path('site/latest.json')
if not REPORT.is_file():
    raise SystemExit('Missing site/latest.json; run agent.py first')
data=json.loads(REPORT.read_text(encoding='utf-8'))
pairs=data.get('watchlist',[])
current=data.get('current',[])
if not isinstance(pairs,list) or not isinstance(current,list):
    raise SystemExit('Unexpected latest.json schema')

# Avoid sending duplicates if a source assigns the same article to several pairs.
def relevant(pair):
    found=[x for x in current if pair in x.get('pairs',[]) and x.get('date') and x.get('url')]
    unique={x['url']:x for x in found}
    return sorted(unique.values(),key=lambda x:x['date'],reverse=True)

covered=sum(bool(relevant(pair)) for pair in pairs)
updated=data.get('updated','')
try: stamp=datetime.fromisoformat(updated).strftime('%Y-%m-%d %H:%M')
except ValueError: stamp=updated[:16] or 'Okänd tid'

plain=[f'FOREX BANKMONITOR | {stamp}',
       f'{covered} av {len(pairs)} valutapar har aktuella verifierade analyser.',
       f'{len(current)} verifierade artiklar i senaste körningen.',
       '', 'AKTUELLA ANALYSER PER VALUTAPAR', '']

sections=[]
for pair in pairs:
    entries=relevant(pair)
    plain.append(pair+' ('+str(len(entries))+' aktuella)')
    if not entries:
        plain.append('  Ingen aktuell verifierad analys tillgänglig.')
    else:
        for x in entries:
            plain.append('  '+x['date']+' | '+x.get('bank','Källa okänd')+' | '+x.get('category','Analys'))
            plain.append('  '+x.get('title','Artikel'))
            plain.append('  '+x['url'])
    plain.append('')
    if entries:
        article_html=''.join(
            '<div class="item"><a href="'+html.escape(x['url'],quote=True)+'">'+html.escape(x.get('title','Artikel'))+'</a>'
            '<div class="meta">'+html.escape(x['date'])+' · '+html.escape(x.get('bank','Okänd källa'))+' · '+html.escape(x.get('category','Analys'))+'</div></div>'
            for x in entries)
    else:
        article_html='<p class="empty">Ingen aktuell verifierad analys tillgänglig.</p>'
    badge=('<span class="badge good">'+str(len(entries))+' aktuella</span>' if entries
           else '<span class="badge warn">Saknar analys</span>')
    sections.append('<section><div class="heading"><h2>'+html.escape(pair)+'</h2>'+badge+'</div>'+article_html+'</section>')

plain.extend(['Ej verifierade sökträffar och historiska analyser ingår inte som aktuella.',
              'Fullständig källstatus och historik finns på Forex Bankmonitor-dashboarden.'])
styles='''body{margin:0;background:#f1f5f9;font:15px/1.5 Arial,sans-serif;color:#213348}.wrap{max-width:760px;margin:auto;padding:22px}.hero{background:#0b4764;color:#fff;border-radius:14px;padding:26px}.hero h1{margin:0 0 8px;font-size:24px}.summary{background:white;padding:18px;border-radius:12px;margin:16px 0}.cards{display:block}section{background:#fff;border:1px solid #e2e9ef;border-radius:12px;padding:17px;margin:12px 0}.heading{display:flex;justify-content:space-between;align-items:center;gap:10px}h2{font-size:19px;margin:0 0 10px}.badge{font-size:12px;font-weight:bold;padding:5px 10px;border-radius:15px}.good{background:#d9f5e6;color:#116343}.warn{background:#fff1d5;color:#885200}.item{border-top:1px solid #e9edf3;padding:10px 0}.item a{color:#00679c;font-weight:bold;text-decoration:none}.meta{font-size:12px;color:#607184;margin-top:4px}.empty,.note{color:#66798b}.footer{font-size:12px;color:#65758a;margin:18px 0}'''
html_body='<!doctype html><html lang="sv"><head><meta charset="utf-8"><style>'+styles+'</style></head><body><div class="wrap">'
html_body+='<div class="hero"><h1>Forex Bankmonitor</h1><div>Daglig översikt · '+html.escape(stamp)+'</div></div>'
html_body+='<div class="summary"><strong>'+str(covered)+' av '+str(len(pairs))+' valutapar</strong> har aktuella verifierade analyser.<br>'+str(len(current))+' verifierade artiklar totalt.</div>'
html_body+='<div class="cards">'+''.join(sections)+'</div>'
html_body+='<p class="note">Endast analyser med verifierat publiceringsdatum ingår. Ej verifierade sökträffar och äldre rapporter visas separat på dashboarden.</p>'
html_body+='<p class="footer">Automatisk källöversikt, inte investeringsrådgivning. Ingen AI-genererad marknadsbedömning.</p></div></body></html>'

required=['SMTP_HOST','SMTP_USER','SMTP_PASSWORD','SMTP_FROM','REPORT_TO']
missing=[k for k in required if not os.getenv(k)]
if missing:raise SystemExit('Missing SMTP settings: '+', '.join(missing))
msg=EmailMessage()
msg['From']=os.environ['SMTP_FROM']
msg['To']=os.environ['REPORT_TO']
msg['Subject']='Forex Bankmonitor | '+str(covered)+'/'+str(len(pairs))+' valutapar | '+stamp[:10]
msg.set_content('\n'.join(plain))
msg.add_alternative(html_body,subtype='html')
with smtplib.SMTP(os.environ['SMTP_HOST'],int(os.getenv('SMTP_PORT','587')),timeout=25) as smtp:
    smtp.starttls()
    smtp.login(os.environ['SMTP_USER'],os.environ['SMTP_PASSWORD'])
    smtp.send_message(msg)
print('Email report v17 sent:',covered,'/',len(pairs),'pairs;',len(current),'verified articles')
