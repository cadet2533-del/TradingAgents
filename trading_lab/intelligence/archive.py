"""Audit the immutable third-party export without republishing its trade ledger."""
import csv
import gzip
import hashlib
import io
import re
from collections import Counter
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from urllib.request import Request, urlopen

REVISION = "e4bad51cdda2867d41f04a67201ac7d720713b58"
URL = f"https://raw.githubusercontent.com/hiralsarkar/Trader-Sentiment-Analysis/{REVISION}/data/historical_data.csv.gz"
BLOB = "4e17fa32e07c6fe72de4df0fab39a1c15fc265fe"
COINS = {"BTC", "ETH"}


def audit():
    with urlopen(Request(URL, headers={"User-Agent": "TradingAgents-data-audit"}), timeout=30) as resp:
        data = resp.read(12_000_000)
    git_sha = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
    if git_sha != BLOB:
        raise ValueError(f"Git blob mismatch {git_sha}")
    seen = {}
    accounts = {}
    all_accounts = set()
    target_accounts = set()
    quality = Counter()
    duplicates = conflicts = total = 0
    ist = timezone(timedelta(hours=5, minutes=30))
    first_min = last_min = None
    with gzip.open(io.BytesIO(data), "rt", encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        for row in rows:
            total += 1
            account = row["Account"].lower()
            all_accounts.add(account)
            if row["Coin"] not in COINS:
                continue
            quality["target_rows"] += 1
            target_accounts.add(account)
            try:
                minute = datetime.strptime(row["Timestamp IST"], "%d-%m-%Y %H:%M").replace(tzinfo=ist)
                utc = minute.astimezone(timezone.utc).isoformat(timespec="minutes")
                first_min = min(first_min or utc, utc)
                last_min = max(last_min or utc, utc)
            except ValueError:
                quality["unreadable_local_minute"] += 1
            exact_stamp = re.fullmatch(r"[0-9]{13}", row["Timestamp"].strip())
            exact_id = re.fullmatch(r"[0-9]+", row["Trade ID"].strip())
            quality["inexact_timestamp"] += int(not exact_stamp)
            quality["inexact_trade_id"] += int(not exact_id)
            if not (exact_stamp and exact_id):
                quality["excluded_rows"] += 1
                continue
            stamp = int(row["Timestamp"])
            key = (account, row["Coin"], stamp, row["Trade ID"])
            fields = (row["Transaction Hash"], row["Side"], row["Size Tokens"],
                      row["Execution Price"], row["Closed PnL"], row["Fee"])
            if key in seen:
                duplicates += 1
                conflicts += int(seen[key] != fields)
                continue
            seen[key] = fields
            gross, fee = map(Decimal, fields[-2:])
            item = accounts.setdefault(account, dict(fills=0, gross=Decimal(0), fee=Decimal(0),
                                                     first_ms=stamp, last_ms=stamp))
            item["fills"] += 1
            item["gross"] += gross
            item["fee"] += fee
            item["first_ms"] = min(item["first_ms"], stamp)
            item["last_ms"] = max(item["last_ms"], stamp)
        columns = rows.fieldnames
    usable = not conflicts and not quality["excluded_rows"] and bool(seen)
    signs = Counter()
    for item in accounts.values():
        proxy = item["gross"] - item["fee"]
        sign = "positive" if proxy > 0 else "negative" if proxy < 0 else "flat"
        signs[sign] += 1
        item.update(gross=str(item["gross"]), fee=str(item["fee"]), difference=str(proxy), sign=sign)
    return dict(url=URL, git_blob=git_sha, bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
                columns=columns, raw_rows=total, all_accounts=len(all_accounts), coins=sorted(COINS),
                unique_fills=len(seen), duplicate_keys=duplicates, conflicting_keys=conflicts,
                target_accounts=len(target_accounts), quality=dict(quality),
                first_local_minute_utc=first_min, last_local_minute_utc=last_min,
                rankable_with_protocol=usable, signs=dict(signs) if usable else None,
                by_account=accounts if usable else None)
