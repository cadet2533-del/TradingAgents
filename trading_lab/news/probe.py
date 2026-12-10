"""Probe source history without price or outcome data."""
import concurrent.futures
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import sys
from urllib.request import Request,urlopen
from zipfile import ZipFile


def probe(item):
    url,kind=item; row=dict(url=url)
    try:
        with urlopen(Request(url,headers={'User-Agent':'TradingAgents public historical research'}), timeout=20) as r:
            data=r.read(15_000_001);row.update(http=r.status,modified=r.headers.get('Last-Modified'),bytes=len(data),sha256=hashlib.sha256(data).hexdigest())
        if kind=='gkg':
            with ZipFile(io.BytesIO(data)) as z:
                lines=z.read(z.namelist()[0]).decode('utf-8','replace').splitlines()
            row['lines']=len(lines);row['tags']=sorted(set(re.findall(r'<([A-Za-z_]+)>',' '.join(l.split('\t')[-1] for l in lines[:100]))));row['example']=[l.split('\t')[4] for l in lines[:2]]
            row['publishers']=[(fields[3],fields[4],fields[-1][:350]) for l in lines if len(fields:=l.split('\t'))>=27 and re.search(r'coindesk|cointelegraph|decrypt\.co|kraken|sec.gov|binance|theblock.co|bitcoinmagazine|coinbase|cryptoslate',fields[3],re.I)][:8]
        if kind=='irc':row['edges']=[data[:200].decode(errors='replace'),data[-200:].decode(errors='replace')];row['lines']=len(data.splitlines())
        if kind=='json':row['keys']=list(json.loads(data))[:12]
    except Exception as exc:row['error']=str(exc)
    return row


if __name__=='__main__':
    samples=[(f'https://data.gdeltproject.org/gdeltv2/{t}.gkg.csv.zip','gkg') for t in ('20230103120000','20250501120000','20261105120000')]+[(f'https://gnusha.org/bitcoin-core-dev/{d}.log','irc') for d in ('2023-01-03','2025-05-01','2026-11-05')]+[(u,k) for k,u in [('json','https://arctic-shift.photon-reddit.com/api/posts/search?subreddit=Bitcoin&after=2024-01-01&before=2024-01-02&limit=2'),('web','https://status.kraken.com/history?page=1'),('json','https://status.exchange.coinbase.com/api/v2/incidents.json'),('web','https://www.sec.gov/newsroom/press-releases'),('web','https://www.coindesk.com/arc/outboundfeeds/rss'),('web','https://x.com/SECGov'),('irc','https://www.erisian.com.au/bitcoin-core-dev/log-2025-05-01.html')]]
    with concurrent.futures.ThreadPoolExecutor(5) as pool:rows=list(pool.map(probe,samples))
    out=Path(sys.argv[1]);out.parent.mkdir(parents=True,exist_ok=True);out.write_text(json.dumps(rows,indent=2)+'\n')
