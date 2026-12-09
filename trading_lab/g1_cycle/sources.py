"""Inventory of primary public sources. Reads release metadata, never subsequent returns."""

import argparse
import hashlib
import html
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

FED = 'https://www.federalreserve.gov'
CALENDAR = FED + '/monetarypolicy/fomccalendars.htm'
BINANCE = 'https://data.binance.vision/data/futures/um'
DATE = re.compile(r'monetary(20\d{6})[a-z]\.htm$')
RELEASE = re.compile(r'For release at\s+(\d{1,2}):(\d{2})\s*([ap])\.?m\.?\s+(EST|EDT)', re.I)


def fetch(url, maximum=3_000_000):
    row = {'url': url}
    for attempt in range(3):
        try:
            request = Request(url, headers={'User-Agent': 'AI-Trading-Lab primary-source research'})
            with urlopen(request, timeout=18) as response:
                body = response.read(maximum + 1)
                if len(body) > maximum:
                    raise ValueError('response exceeds inventory limit')
                row.update(status=response.status, sha256=hashlib.sha256(body).hexdigest(), bytes=len(body))
                break
        except (HTTPError, URLError, OSError, ValueError) as exc:
            row.update(status=getattr(exc, 'code', None), error=str(exc))
            if row['status'] in (403, 404) or attempt == 2:
                body = b''
                break
            time.sleep(2**attempt)
    row['retrieved_utc'] = datetime.now(timezone.utc).isoformat()
    return row, body


def release_time(url, body):
    text = ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', body.decode('utf-8', 'replace'))).split())
    if 'Federal Reserve issues FOMC statement' not in text:
        return None
    date = DATE.search(url)
    clock = RELEASE.search(text)
    if not date or not clock:
        return None
    hour, mins, part, tz = clock.groups()
    stamp = datetime.strptime(date[1], '%Y%m%d').replace(hour=int(hour) % 12 + 12 * (part.lower() == 'p'), minute=int(mins), tzinfo=ZoneInfo('America/New_York'))
    if stamp.tzname() != tz.upper() or stamp.strftime('%B') + ' ' + str(stamp.day) + ', ' + str(stamp.year) not in text:
        return None
    return stamp.astimezone(timezone.utc).isoformat()


def inventory():
    records = []
    checksums = json.loads(Path('trading_lab/results/futures/manifest.json').read_text())['archive_sha256']
    for symbol in ('BTCUSDT', 'ETHUSDT', 'SOLUSDT'):
        for path in (f'klines/{symbol}/1m/{symbol}-1m-2023-01.zip', f'fundingRate/{symbol}/{symbol}-fundingRate-2023-01.zip'):
            row, body = fetch(f'{BINANCE}/monthly/{path}.CHECKSUM')
            row['matches_g0'] = bool(body) and body.split()[0].decode('ascii') == checksums[path]
            records.append(row)
    for product in ('aggTrades', 'bookTicker', 'liquidationSnapshot'):
        date = '2024-01-03'
        row, _ = fetch(f'{BINANCE}/daily/{product}/BTCUSDT/BTCUSDT-{product}-{date}.zip.CHECKSUM')
        records.append(dict(row, scope='one day availability probe only'))
    calendar, page = fetch(CALENDAR)
    links = sorted(set(urljoin(CALENDAR, href) for href in re.findall(r'href=["\']([^"\']*pressreleases/monetary20\d{6}[a-z]\.htm)["\']', page.decode('utf-8', 'replace'), re.I)))
    releases, seen = [], set()
    for url in links:
        date = DATE.search(url)[1]
        if '20230101' <= date < '20261201':
            row, body = fetch(url)
            stamp = release_time(url, body)
            if stamp and stamp not in seen:
                seen.add(stamp)
                row['official_release_utc'] = stamp
            releases.append(row)
    return {'source_commit': os.getenv('GITHUB_SHA'), 'ci_run': os.getenv('GITHUB_RUN_ID'), 'binance': records, 'calendar': calendar, 'fed_pages': releases, 'release_count': len(seen), 'timestamp_basis': 'Official printed release time. Historical receipt latency and original published text version are unverified. No text, surprises, calendars of anticipated dates or later revisions used.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    out = parser.parse_args().output
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(inventory(), indent=2) + '\n')
