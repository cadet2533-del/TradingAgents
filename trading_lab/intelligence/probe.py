"""Bounded public-data availability audit. No trading endpoints or credentials."""
import gzip
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from . import archive

HL = "https://api.hyperliquid.xyz/info"
DY = "https://indexer.dydx.trade/v4"
PM = "https://data-api.polymarket.com"
MARKET = "0x1fad72fae204143ff1c3035e99e7c0f65ea8d5cd9bd1070987bd1a3316f772be"
# Public integration example, used only to test whether an address is queryable.
DY_ADDRESS = "dydx1m9hg73dtn5ku8ulmj8rjmdqh0hk7uuhawc69cn"
END = "2025-01-15T12:00:00.000Z"


def now():
    return datetime.now(timezone.utc).isoformat()


def fetch(evidence, name, url, *, params=None, body=None):
    if params:
        url += "?" + urlencode(params)
    payload = json.dumps(body).encode() if body is not None else None
    headers = {"User-Agent": "TradingAgents-public-data-audit/1.0", "Accept": "application/json"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    item = dict(url=url, request=body, started_utc=now(), method="GET" if body is None else "POST")
    evidence[name] = item
    try:
        try:
            response = urlopen(Request(url, data=payload, headers=headers), timeout=12)
        except HTTPError as exc:
            response = exc
        with response:
            data = response.read(2_000_001)
            item.update(status=response.status, server_date=response.headers.get("Date"))
        if len(data) > 2_000_000:
            raise ValueError("response exceeds audit byte budget")
        item["text"] = data.decode("utf-8")
        item["sha256"] = hashlib.sha256(data).hexdigest()
        if response.status == 200:
            return json.loads(item["text"])
    except (OSError, URLError, ValueError) as exc:
        item["error"] = str(exc)
    finally:
        item["received_utc"] = now()
        time.sleep(0.35)
    return None


def wallet(value):
    return isinstance(value, str) and re.fullmatch(r"0x[0-9a-fA-F]{40}", value)


def collect():
    day = datetime.now(timezone.utc).date().isoformat()
    if day != "2026-12-10":
        raise SystemExit("Live pilot is dated 2026-12-10 UTC. Use offline verification for this snapshot.")
    evidence = {}
    market = fetch(evidence, "hl_market", HL, body={"type": "recentTrades", "coin": "BTC"})
    if isinstance(market, list) and market:
        end = max(row["time"] for row in market)
        accounts = []
        for row in sorted(market, key=lambda x: (x["time"], x["tid"])):
            for addr in row.get("users", []):
                if wallet(addr) and addr.lower() not in accounts:
                    accounts.append(addr.lower())
        for i, addr in enumerate(accounts[:6]):
            for tag, query in (
                ("fills", dict(type="userFillsByTime", startTime=end-300_000, endTime=end, aggregateByTime=False)),
                ("portfolio", dict(type="portfolio")),
                ("state", dict(type="clearinghouseState")),
                ("funding", dict(type="userFunding", startTime=end-86_400_000, endTime=end)),
                ("ledger", dict(type="userNonFundingLedgerUpdates", startTime=end-86_400_000, endTime=end)),
            ):
                fetch(evidence, f"hl_{i}_{tag}", HL, body=dict(user=addr, **query))

    for ticker in ("BTC-USD", "ETH-USD"):
        fetch(evidence, "dy_funding_"+ticker, f"{DY}/historicalFunding/{ticker}",
              params=dict(limit=3, effectiveBeforeOrAt=END))
        fetch(evidence, "dy_price_"+ticker, f"{DY}/candles/perpetualMarkets/{ticker}",
              params=dict(resolution="1MIN", limit=3, fromISO="2025-01-15T11:58:00.000Z", toISO=END))
    for endpoint in ("fills", "transfers", "perpetualPositions", "historical-pnl"):
        fetch(evidence, "dy_"+endpoint, DY+"/"+endpoint, params=dict(address=DY_ADDRESS, subaccountNumber=0, limit=3))

    trades = fetch(evidence, "pm_market", PM+"/trades", params=dict(market=MARKET, limit=8, takerOnly="false"))
    if isinstance(trades, list):
        accounts = list(dict.fromkeys(r["proxyWallet"].lower() for r in trades
                                      if r.get("conditionId") == MARKET and wallet(r.get("proxyWallet"))))
        for i, addr in enumerate(accounts[:4]):
            fetch(evidence, f"pm_{i}_closed", PM+"/closed-positions",
                  params=dict(user=addr, market=MARKET, limit=10))
            fetch(evidence, f"pm_{i}_fills", PM+"/trades",
                  params=dict(user=addr, market=MARKET, limit=5, takerOnly="false"))
    return evidence


def encode(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def main():
    directory = Path(sys.argv[1])
    directory.mkdir(parents=True, exist_ok=True)
    evidence = collect()
    bundle = gzip.compress(encode(evidence), mtime=0)
    (directory/"responses.json.gz").write_bytes(bundle)
    try:
        historical = archive.audit()
    except (OSError, ValueError, KeyError) as exc:
        historical = {"url": archive.URL, "error": str(exc)}
    (directory/"historical.json").write_bytes(encode(historical))
    manifest = {k: {p: v for p, v in entry.items() if p != "text"} for k, entry in evidence.items()}
    manifest = dict(requests=manifest, captured_utc=now(), bundle_sha256=hashlib.sha256(bundle).hexdigest(),
                    historical_report_sha256=hashlib.sha256(encode(historical)).hexdigest())
    (directory/"manifest.json").write_bytes(encode(manifest))


if __name__ == "__main__":
    main()
