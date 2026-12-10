"""Collect only price-blind, timestamped archive windows. No contemporary article bodies."""

import argparse
import concurrent.futures
import hashlib
import html
import io
import json
import re
import time
from bisect import bisect_left
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen
from zipfile import ZipFile
from zoneinfo import ZoneInfo

UTC = timezone.utc
PACIFIC = ZoneInfo("America/Los_Angeles")
ROOT = Path("trading_lab/results")
EP = ROOT / "selloff/historical-episodes.jsonl"
MEDIA = (
    "coindesk.com",
    "cointelegraph.com",
    "decrypt.co",
    "theblock.co",
    "bitcoinmagazine.com",
    "cryptoslate.com",
    "blockworks.co",
    "thedefiant.io",
)
OFFICIAL = (
    "sec.gov",
    "cftc.gov",
    "federalreserve.gov",
    "coinbase.com",
    "binance.com",
    "kraken.com",
)
DOMAINS = MEDIA + OFFICIAL
CRYPTO = re.compile(
    r"\b(bitcoin|btc|ether|ethereum|eth|crypto(?:currency)?|digital assets?|stablecoins?|blockchain|spot etf|fomc|monetary policy)\b",
    re.I,
)
NOTICE = re.compile(
    r"news|press|announcement|blog|statement|release|enforcement|litigation|incident|status|support",
    re.I,
)
POS = re.compile(
    r"\b(approv(?:e|al|ed|es)|adopt(?:ion|ed|s)?|recover(?:y|ies|s|ed)?|bullish|rally|rallies|inflows?|launch(?:es|ed)?|resum(?:e|ed|es)|restor(?:ed|es)|gain(?:s|ed)?)\b",
    re.I,
)
NEG = re.compile(
    r"\b(hack(?:ed|s)?|breach(?:es)?|exploit(?:ed|s)?|halt(?:ed|s)?|outage|lawsuit|sues?|selloff|sell-off|ban(?:ned|s)?|bearish|crash(?:es|ed)?|outflows?|liquidat(?:ion|ions|ed)|reject(?:s|ed|ion)?)\b",
    re.I,
)
RECAP = re.compile(
    r"\b(daily roundup|weekly roundup|news roundup|week in review|press release distribution|sponsored content|press release by|reprinted with permission)\b",
    re.I,
)
URL = re.compile(r"https?://[^\s<>]+", re.I)


def utc(t):
    return datetime.fromtimestamp(t, UTC).isoformat()


def timestamp(s):
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def digest(b):
    return hashlib.sha256(b).hexdigest()


def canonical(url):
    p = urlsplit(html.unescape(url).strip())
    return urlunsplit(
        ("https", p.netloc.lower().removeprefix("www."), p.path.rstrip("/"), "", "")
    )


def get(url, limit):
    for i in range(3):
        try:
            with urlopen(
                Request(
                    url,
                    headers={
                        "User-Agent": "TradingAgents public academic archive audit"
                    },
                ),
                timeout=30,
            ) as r:
                body = r.read(limit + 1)
                mod = r.headers.get("Last-Modified")
                if len(body) > limit:
                    raise ValueError("oversize archive")
                return body, int(
                    parsedate_to_datetime(mod).timestamp()
                ) if mod else None
        except HTTPError as e:
            if i == 2 or e.code not in (429, 500, 502, 503, 504):
                raise
            time.sleep(
                min(
                    60,
                    max(
                        2**i,
                        int(e.headers.get("Retry-After", "3"))
                        if str(e.headers.get("Retry-After", "")).isdigit()
                        else 3,
                    ),
                )
            )
        except OSError:
            if i == 2:
                raise
            time.sleep(2**i)


def decisions():
    episodes = [json.loads(line) for line in EP.read_text().splitlines()]
    assert len(episodes) == 1784
    times = {timestamp(e["utc"]) for e in episodes}
    controls = {
        int(datetime(y, m, d, 12, tzinfo=UTC).timestamp())
        for y in range(2023, 2027)
        for m in range(1, 13)
        if (y, m) < (2026, 12)
        for d in (1, 15)
    }
    return sorted(times | controls), controls


def domain_of(s):
    h = urlsplit(s).hostname or ""
    return next((v for v in DOMAINS if h == v or h.endswith("." + v)), None)


def tag(extra, name):
    m = re.search(b"<" + name + b">(.*?)</" + name + b">", extra, re.S | re.I)
    return html.unescape(m[1].decode("utf-8", "replace")).strip() if m else ""


def archive_quarter(nominal):
    dt = datetime.fromtimestamp(nominal, UTC)
    url = f"https://data.gdeltproject.org/gdeltv2/{dt:%Y%m%d%H%M%S}.gkg.csv.zip"
    meta = dict(t=nominal, url=url)
    records = []
    try:
        data, mod = get(url, 45_000_000)
        meta.update(sha256=digest(data), last_modified=mod)
        if mod is None or abs(mod - nominal) > 3600:
            raise ValueError("unverified historical availability time")
        with ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
            if len(names) != 1 or z.getinfo(names[0]).file_size > 300_000_000:
                raise ValueError("invalid ZIP member")
            lines = 0
            with z.open(names[0]) as stream:
                for line in stream:
                    p = line.split(b"\t", 5)
                    if len(p) < 6 or p[1][:14] != dt.strftime("%Y%m%d%H%M%S").encode():
                        raise ValueError("malformed/cross-batch GKG record")
                    lines += 1
                    domain = p[3].decode("utf-8", "ignore").lower().removeprefix("www.")
                    if not any(
                        domain == d or domain.endswith("." + d) for d in DOMAINS
                    ):
                        continue
                    ref = p[4].decode("utf-8", "replace")
                    source = domain_of(ref)
                    if source is None:
                        continue
                    extra = p[5].rsplit(b"\t", 1)[-1]
                    title = tag(extra, b"PAGE_TITLE")
                    raw_time = tag(extra, b"PAGE_PRECISEPUBTIMESTAMP")
                    typ = "official" if source in OFFICIAL else "news"
                    if typ == "official" and not (
                        NOTICE.search(ref) and CRYPTO.search(ref + " " + title)
                    ):
                        continue
                    if RECAP.search(title):
                        continue
                    published = None
                    if re.fullmatch(r"\d{14}", raw_time) and raw_time[8:] != "000000":
                        try:
                            published = int(
                                datetime.strptime(raw_time, "%Y%m%d%H%M%S")
                                .replace(tzinfo=UTC)
                                .timestamp()
                            )
                        except ValueError:
                            pass
                    seen = max(mod, nominal)
                    valid = bool(title) and published is not None and published <= seen
                    records.append(
                        dict(
                            kind=typ,
                            source=source,
                            url=canonical(ref),
                            title=title[:500],
                            published=published,
                            seen=seen,
                            available=seen + 60,
                            qualified=valid,
                            positive=bool(POS.search(title)),
                            negative=bool(NEG.search(title)),
                            batch=nominal,
                        )
                    )
        if lines < 1:
            raise ValueError("empty batch")
        meta.update(ok=True, rows=lines, items=len(records))
    except (
        OSError,
        ValueError,
        RuntimeError,
        EOFError,
        __import__("zipfile").BadZipFile,
    ) as e:
        meta.update(ok=False, error=str(e))
        records = []
    return meta, records


def log_dates(t):
    return {
        datetime.fromtimestamp(v, PACIFIC).date().isoformat() for v in (t - 3720, t)
    }


def archive_day(date):
    url = f"https://gnusha.org/bitcoin-core-dev/{date}.log"
    meta = dict(date=date, url=url)
    records = []
    try:
        body, mod = get(url, 4_000_000)
        meta.update(sha256=digest(body), last_modified=mod)
        lines = body.decode("utf-8", "replace").splitlines()
        start = datetime.fromisoformat(date).replace(tzinfo=PACIFIC)
        end = start + timedelta(days=1)
        if start.utcoffset() != end.utcoffset():
            raise ValueError("DST transition day")
        if not (
            mod
            and abs(mod - end.timestamp()) < 300
            and lines[0].startswith("--- Log opened " + start.strftime("%a %b %d"))
            and lines[-1].startswith("--- Log closed " + end.strftime("%a %b %d"))
        ):
            raise ValueError("cannot confirm complete local day and UTC offset")
        if any(
            "--- Log opened" in logline
            or "--- Log closed" in logline
            or re.search(
                r"disconnected from server|connection (?:lost|to .* lost)|netsplit|you have been kicked",
                logline,
                re.I,
            )
            for logline in lines[1:-1]
        ):
            raise ValueError("possible mid-day logger disconnect or netsplit")
        for i, line in enumerate(lines, 1):
            m = re.match(r"^(\d\d):(\d\d)\s+<\s*[@+%~& ]?([^> ]+)\s*>\s+(.*)", line)
            if not m:
                continue
            hour, minute, nick, raw = m.groups()
            if re.search(
                r"bot$|^bitcoin-git|^gh-|^gribble$|^bitcoin-gh|^sipa-git", nick, re.I
            ) or raw.startswith(("[bitcoin/", "[bitcoin:", "***")):
                continue
            # Dated raw IRC stream. Numeric time is the end of the original minute.
            pub = (
                int(start.replace(hour=int(hour), minute=int(minute)).timestamp()) + 60
            )
            links = []
            for v in URL.findall(raw):
                try:
                    links.append(digest(canonical(v.rstrip(".,)")).encode()))
                except ValueError:
                    pass
            text = " ".join(raw.lower().split())
            records.append(
                dict(
                    kind="social",
                    source="bitcoin-core-dev",
                    url=url + "#L" + str(i),
                    published=pub,
                    seen=pub,
                    available=pub + 60,
                    qualified=True,
                    key=digest(text.encode()),
                    links=links,
                    positive=bool(POS.search(raw)),
                    negative=bool(NEG.search(raw)),
                )
            )
        meta.update(ok=True, items=len(records), lines=len(lines))
    except (OSError, ValueError, IndexError) as e:
        meta.update(ok=False, error=str(e))
        records = []
    return meta, records


def collect(shard, out):
    times, _ = decisions()
    times = [
        t
        for t in times
        if (
            (datetime.fromtimestamp(t, UTC).year - 2023) * 12
            + datetime.fromtimestamp(t, UTC).month
            - 1
        )
        // 4
        == shard
    ]
    quarters = sorted({t - j * 900 for t in times for j in (1, 2, 3, 4)})
    dates = sorted({d for t in times for d in log_dates(t)})
    state = {"gkg": [], "irc": [], "items": []}
    for kind, keys, fn, workers in [
        ("gkg", quarters, archive_quarter, 4),
        ("irc", dates, archive_day, 2),
    ]:
        with concurrent.futures.ThreadPoolExecutor(workers) as pool:
            for meta, items in pool.map(fn, keys):
                state[kind].append(meta)
                for r in items:
                    i = bisect_left(times, r["available"])
                    if i < len(times) and times[i] - r["available"] <= 3600:
                        state["items"].append(r)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{shard:02}.json").write_text(
        json.dumps(state, separators=(",", ":")) + "\n"
    )
    print({k: len(v) for k, v in state.items()}, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("shard", type=int, choices=range(12))
    p.add_argument("out", type=Path)
    args = p.parse_args()
    collect(args.shard, args.out)
