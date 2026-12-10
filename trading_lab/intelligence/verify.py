"""Recompute the dated pilot from the checked-in responses, entirely offline."""
import gzip
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .probe import END, MARKET


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def response(record):
    return json.loads(record["text"])


def check_bodies(records):
    for name, row in records.items():
        check(datetime.fromisoformat(row["received_utc"]) >= datetime.fromisoformat(row["started_utc"]), name)
        if "text" in row:
            check(sha(row["text"].encode()) == row["sha256"], name)
        else:
            check(bool(row.get("error")), name)


def hl_summary(records):
    market = response(records["hl_market"])
    by_order = sorted(market, key=lambda x: (x["time"], x["tid"]))
    accounts = list(dict.fromkeys(a.lower() for row in by_order for a in row["users"]))[:6]
    check(len(accounts) == 6, "unverified cohort")
    observed = datetime.fromisoformat(records["hl_market"]["received_utc"]).timestamp()
    newest = by_order[-1]["time"]
    sides_matched = 0
    matched_orders = set()
    table = []
    for i, account in enumerate(accounts):
        keys = {key: records[f"hl_{i}_{key}"] for key in ("fills", "portfolio", "ledger", "funding", "state")}
        check(all(r["request"]["user"] == account and r["status"] == 200 for r in keys.values()), account)
        fills = response(keys["fills"])
        query = keys["fills"]["request"]
        check(query["startTime"] == newest - 300000 and query["endTime"] == newest, "window")
        lookup = {}
        for fill in fills:
            check(query["startTime"] <= fill["time"] <= query["endTime"], "fill time")
            key = (fill["coin"], fill["time"], fill["tid"], fill["side"])
            check(key not in lookup, "duplicate fill")
            lookup[key] = fill
        for row in market:
            for j, addr in enumerate(row["users"]):
                if addr.lower() != account:
                    continue
                key = (row["coin"], row["time"], row["tid"], ("B", "A")[j])
                match = lookup[key]
                check(all(Decimal(match[f]) == Decimal(row[f]) for f in ("px", "sz")), "market/fill mismatch")
                sides_matched += 1
                matched_orders.add(key[:3])
        portfolio = dict(response(keys["portfolio"]))
        series = portfolio["perpDay"]["pnlHistory"]
        all_time = portfolio["perpAllTime"]["pnlHistory"]
        stamps = [s for s, _ in series]
        check(len(stamps) > 1 and stamps == sorted(stamps), "portfolio time")
        change = Decimal(series[-1][1]) - Decimal(series[0][1])
        table.append(dict(account=account, fills=len(fills), btc=sum(f["coin"] == "BTC" for f in fills),
                          first_pnl_ms=stamps[0], last_pnl_ms=stamps[-1], pnl_change=str(change),
                          sampled_all_time_days=round((all_time[-1][0]-all_time[0][0])/86_400_000, 1),
                          pnl_sign="positive" if change > 0 else "negative" if change < 0 else "flat",
                          funding=len(response(keys["funding"])), ledger=len(response(keys["ledger"])),
                          open_positions=len(response(keys["state"])["assetPositions"])))
    return dict(accounts=table, signs=dict(Counter(r["pnl_sign"] for r in table)),
                market_rows=len(market), matched_participant_sides=sides_matched,
                matched_distinct_market_trades=len(matched_orders),
                observed_minus_newest_seconds=round(observed - newest/1000, 3))


def dy_summary(records):
    markets = {}
    cutoff = datetime.fromisoformat(END)
    for symbol in ("BTC-USD", "ETH-USD"):
        candles = response(records["dy_price_"+symbol])["candles"]
        rates = response(records["dy_funding_"+symbol])["historicalFunding"]
        check(candles and rates, symbol)
        for row in candles:
            age = (cutoff - datetime.fromisoformat(row["startedAt"])).total_seconds()
            check(row["ticker"] == symbol and row["resolution"] == "1MIN" and 0 <= age <= 120, symbol)
            check(Decimal(row["low"]) <= Decimal(row["close"]) <= Decimal(row["high"]), symbol)
        for row in rates:
            check(row["ticker"] == symbol and datetime.fromisoformat(row["effectiveAt"]) <= cutoff, symbol)
            check(Decimal(row["rate"]).is_finite(), symbol)
        markets[symbol] = dict(candles=len(candles), funding=len(rates))
    return dict(markets=markets, account_http={key: records["dy_"+key]["status"]
                for key in ("fills", "transfers", "perpetualPositions", "historical-pnl")})


def pm_summary(records):
    result = {}
    for key, record in records.items():
        row = dict(status=record.get("status"), count=None)
        if row["status"] == 200:
            payload = response(record)["data"]
            check(isinstance(payload, list), key)
            params = parse_qs(urlsplit(record["url"]).query)
            check(params["condition"] == [MARKET], key)
            check(all(r["condition_id"] == MARKET for r in payload), key)
            row["count"] = len(payload)
            if "user" in params:
                row["same_wallet_rows"] = sum(r["proxy_wallet"].lower() == params["user"][0] for r in payload)
            if key.endswith("_closed"):
                row["realized_pnl"] = [r.get("realized_pnl") for r in payload]
        result[key] = row
    return result


def depth_summary(directory, accounts):
    raw = (directory/"depth.json.gz").read_bytes()
    pages = json.loads(gzip.decompress(raw))
    check_bodies(pages)
    rows = []
    for i, member in enumerate(accounts):
        for day in ("2026-11-10", "2026-12-03"):
            record = pages[f"{i}_{day}"]
            req = record["request"]
            start = int(datetime.fromisoformat(day+"T00:00:00+00:00").timestamp()*1000)
            end = start + 86_400_000 - 1
            check(req["user"] == member["account"] and (req["startTime"], req["endTime"]) == (start, end), day)
            info = dict(account=member["account"], day=day, label_on_dec10=member["pnl_sign"],
                        http=record.get("status"), returned=None)
            if info["http"] == 200:
                fills = response(record)
                check(isinstance(fills, list), day)
                check(all(start <= f["time"] <= end and Decimal(f["sz"]) > 0
                          and Decimal(f["px"]) > 0 and f["side"] in ("A", "B") for f in fills), day)
                keys = {(f["coin"], f["tid"], f["time"], f["side"]) for f in fills}
                check(len(keys) == len(fills), "duplicate historical fill")
                info.update(returned=len(fills), btc=sum(f["coin"] == "BTC" for f in fills),
                            eth=sum(f["coin"] == "ETH" for f in fills),
                            at_fill_limit=len(fills) == 2000)
            rows.append(info)
    check(len(rows) == len(pages), "depth page count")
    return dict(pages=rows, sha256=sha(raw))


def summarize(directory):
    manifest = read(directory/"manifest.json")
    bundle = (directory/"responses.json.gz").read_bytes()
    check(sha(bundle) == manifest["bundle_sha256"], "snapshot hash")
    check(sha((directory/"historical.json").read_bytes()) == manifest["historical_report_sha256"], "initial archive hash")
    records = json.loads(gzip.decompress(bundle))
    check({key: {k: v for k, v in row.items() if k != "text"} for key, row in records.items()}
          == manifest["requests"], "manifest entries")
    check_bodies(records)
    extra = read(directory/"supplement.json")
    check_bodies(extra["requests"])
    hl = hl_summary(records)
    return dict(hyperliquid=hl, historical_depth=depth_summary(directory, hl["accounts"]), dydx=dy_summary(records),
                polymarket_v1=records["pm_market"]["status"], polymarket_v2=pm_summary(extra["requests"]),
                archive=extra["historical"], supplement_sha256=sha((directory/"supplement.json").read_bytes()))


if __name__ == "__main__":
    print(json.dumps(summarize(Path(sys.argv[1])), indent=2, sort_keys=True))
