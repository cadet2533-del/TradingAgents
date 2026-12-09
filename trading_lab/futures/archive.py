"""Download official Binance Vision USD-M archives and validate the minute grid."""

import argparse
import io
import json
import tempfile
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen

import numpy as np
import pandas as pd

SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT")
START, TRAIN_END, VALID_END, END = (
    "2023-01-01",
    "2025-01-01",
    "2026-01-01",
    "2026-12-01",
)
BASE = "https://data.binance.vision/data/futures/um/monthly"
MINUTE_MS = 60_000
COLUMNS = ("open", "high", "low", "close", "volume", "trades", "taker")
CACHE = Path("trading_lab/runs/futures-cache")


def minute(stamp):
    return int(pd.Timestamp(stamp, tz="UTC").timestamp() // 60)


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(data)
            handle.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def get(url, maximum):
    for attempt in range(3):
        try:
            with urlopen(url, timeout=40) as r:
                body = r.read(maximum + 1)
            if len(body) > maximum:
                raise ValueError(f"Oversized archive response: {url}")
            return body
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2**attempt)


def fetch_archive(cache, relative):
    file = cache / relative
    checksum = file.with_suffix(".zip.CHECKSUM")
    if checksum.exists():
        manifest = checksum.read_bytes()
    else:
        manifest = get(f"{BASE}/{relative}.CHECKSUM", 1024)
    sha = manifest.decode("ascii").split()[0].lower()
    if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
        raise ValueError(f"Bad checksum format: {relative}")
    body = file.read_bytes() if file.exists() else None
    if body is None or sha256(body).hexdigest() != sha:
        body = get(f"{BASE}/{relative}", 20_000_000)
        if sha256(body).hexdigest() != sha:
            raise ValueError(f"Binance SHA-256 mismatch: {relative}")
        atomic(file, body)
    if not checksum.exists():
        atomic(checksum, manifest)
    return sha


def paths(symbol, month):
    end = f"{month:%Y-%m}.zip"
    return (
        f"klines/{symbol}/1m/{symbol}-1m-{end}",
        f"fundingRate/{symbol}/{symbol}-fundingRate-{end}",
    )


def fetch_all(cache, start=START, end=END, workers=12):
    months = pd.date_range(start, end, inclusive="left", freq="MS")
    rels = [
        name for market in SYMBOLS for month in months for name in paths(market, month)
    ]
    results = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i, (name, sha) in enumerate(
            zip(
                rels,
                pool.map(lambda name: fetch_archive(cache, name), rels),
                strict=True,
            ),
            1,
        ):
            results[name] = sha
            if i % 40 == 0 or i == len(rels):
                print(f"Verified {i}/{len(rels)} archives", flush=True)
    return results


def read_archive(path, columns):
    with zipfile.ZipFile(path) as archive:
        members = [name for name in archive.namelist() if name.endswith(".csv")]
        if len(members) != 1:
            raise ValueError(f"Expected exactly one CSV member: {path.name}")
        info = archive.getinfo(members[0])
        if info.file_size > 30_000_000:
            raise ValueError(f"Unexpected expanded size: {path.name}")
        raw = archive.read(info)
    skip = not raw.lstrip(b"\xef\xbb\xbf").split(b",", 1)[0].isdigit()
    data = pd.read_csv(
        io.BytesIO(raw), header=None, usecols=columns, skiprows=int(skip)
    )
    return data.to_numpy(dtype=np.float64)


def load(cache, start=START, end=END):
    """Return contiguous float32 price arrays, float64 rates and data coverage metadata."""
    origin, finish = minute(start), minute(end)
    months = pd.date_range(start, end, inclusive="left", freq="MS")
    prices = np.full((len(SYMBOLS), finish - origin, len(COLUMNS)), np.nan, np.float32)
    rates = np.zeros((len(SYMBOLS), finish - origin), np.float64)
    coverage = {}
    for symbol_id, symbol in enumerate(SYMBOLS):
        seen_funding = {}
        breakdown = []
        for month in months:
            kline, funding = paths(symbol, month)
            raw = read_archive(cache / kline, [0, 1, 2, 3, 4, 5, 8, 9])
            timestamps = raw[:, 0].astype(np.int64)
            this = minute(month)
            next_ = minute(month + pd.offsets.MonthBegin())
            indices = timestamps // MINUTE_MS - origin
            o, h, l, c, volume, trades, taker = raw[:, 1:].T
            if (
                len(raw) == 0
                or not np.isfinite(raw[:, :6]).all()
                or np.any(timestamps % MINUTE_MS)
                or np.any(np.diff(timestamps) <= 0)
                or np.min(indices) < this - origin
                or np.max(indices) >= next_ - origin
                or np.any(l <= 0)
                or np.any(h < np.maximum(o, c))
                or np.any(l > np.minimum(o, c))
                or np.any(volume < 0)
            ):
                raise ValueError(f"Invalid kline data in {kline}")
            if len(raw) < 0.99 * (next_ - this):
                raise ValueError(
                    f"Less than 99% minute coverage in {kline}: {len(raw)}/{next_ - this}"
                )
            # Keep valid minute prices when a supplemental exchange field fails
            # its own invariants. Features requiring these fields are excluded.
            bad_flow = (
                ~np.isfinite(trades)
                | ~np.isfinite(taker)
                | (trades < 0)
                | (trades % 1 != 0)
                | (taker < 0)
                | (taker > volume + 1e-8)
            )
            raw[bad_flow, 6:] = np.nan
            prices[symbol_id, indices] = raw[:, 1:]
            fund = read_archive(cache / funding, [0, 1, 2])
            if not np.isfinite(fund).all() or len(fund) < 20:
                raise ValueError(f"Invalid or incomplete funding data in {funding}")
            for stamp, interval, rate in fund:
                nearest = round(stamp / MINUTE_MS)
                if not 0 < interval <= 24 or abs(rate) >= 1:
                    raise ValueError(f"Invalid funding event in {funding}")
                if nearest in seen_funding and seen_funding[nearest] != (
                    rate,
                    interval,
                ):
                    raise ValueError(f"Conflicting funding events in {funding}")
                seen_funding[nearest] = (rate, interval)
            breakdown.append(
                {
                    "month": f"{month:%Y-%m}",
                    "minutes": len(raw),
                    "expected": next_ - this,
                    "funding_rows": len(fund),
                    "invalid_microstructure_rows": int(bad_flow.sum()),
                }
            )
        actual_fund = sorted(
            stamp for stamp in seen_funding if origin <= stamp < finish
        )
        maximum_funding_gap = max(np.diff([origin, *actual_fund, finish]))
        # Funding cadence changes by contract and period. Flag gaps rather than assume 8h everywhere.
        for stamp in actual_fund:
            rates[symbol_id, stamp - origin] = seen_funding[stamp][0]
        coverage[symbol] = {
            "minutes": int(np.isfinite(prices[symbol_id, :, 0]).sum()),
            "expected": finish - origin,
            "funding_events": len(actual_fund),
            "invalid_microstructure_rows": sum(
                row["invalid_microstructure_rows"] for row in breakdown
            ),
            "max_funding_gap_minutes": int(maximum_funding_gap),
            "monthly": breakdown,
        }
        print(
            f"{symbol}: {coverage[symbol]['minutes']} minutes, {len(actual_fund)} funding rows",
            flush=True,
        )
    return prices, rates, coverage


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=CACHE)
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    checksums = fetch_all(args.cache)
    if args.manifest:
        atomic(args.manifest, json.dumps(checksums, indent=2).encode())
