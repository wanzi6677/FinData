"""Build an offline research page from the existing local SQLite pipeline."""
import json
import sqlite3
import sys
from pathlib import Path
from contextlib import closing

root = Path(__file__).resolve().parent
from sample import generate
config = Path(__file__).resolve().parent / '.local-path'
args = [a for a in sys.argv[1:] if not a.startswith('--')]
location = args[0] if args else (config.read_text('utf-8-sig').strip() if config.exists() else '')
demo = not location or '--demo' in sys.argv
source = generate(root/".demo"/"sample.db") if demo else Path(location)
with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro',uri=True)) as db:
    data = []
    for symbol,name,sector in db.execute('SELECT symbol,name,industry FROM stocks ORDER BY symbol'):
        rows=db.execute('SELECT date,open,high,low,close,volume FROM prices WHERE symbol=? ORDER BY date',(symbol,)).fetchall()
        if not rows or len({r[0] for r in rows})!=len(rows) or any(not r[4] or r[4]<=0 for r in rows):
            raise ValueError('Check missing/duplicate dates or invalid closes: '+symbol)
        data.append(dict(code=symbol,name=name,sector=sector,rows=rows))
if len(data)<2: raise ValueError("At least two symbols required")
raw=json.dumps(data,ensure_ascii=False,separators=(',',':')).replace('<',r'\u003c')
html=(root/'page.html').read_text('utf8').replace('/*DATA*/',raw).replace('/*ENGINE*/',(root/'engine.js').read_text('utf8'))
if demo: html=html.replace('离线快照','模拟行情')
(root/'FinData.html').write_text(html,encoding='utf8')
print(len(data),'stocks;',sum(len(s['rows']) for s in data),'observations')
