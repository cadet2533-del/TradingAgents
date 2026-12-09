"""Download and validate immutable public Binance spot candles."""

import json
import tempfile
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen

import numpy as np
import pandas as pd

from trading_lab.settings import HOUR_MS, PAIRS, TIMEFRAME

REVISION = "6a8b837935dbd2e4d34fd9db624a09bf1497714f"
SOURCE = (
    f"https://raw.githubusercontent.com/finom/static-klines/{REVISION}/.klines-cache"
)
COLUMNS = ["date", "open", "high", "low", "close", "volume"]


def atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(payload)
            handle.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def _chunk(cache, pair, month):
    symbol = pair.replace("/", "")
    name = f"{month:%Y-%m-%d}.json"
    path = cache / REVISION / symbol / name
    endpoint = f"{SOURCE}/{symbol}/{TIMEFRAME}/{name}"
    if path.exists():
        payload = path.read_bytes()
    else:
        with urlopen(endpoint, timeout=30) as response:
            payload = response.read(2_000_001)
        if len(payload) > 2_000_000:
            raise ValueError(f"Oversized candle file: {endpoint}")
        json.loads(payload)
        atomic_write(path, payload)
    return (
        pair,
        [row[:6] for row in json.loads(payload)],
        (endpoint, sha256(payload).hexdigest()),
    )


def load_candles(
    cache: Path, start: pd.Timestamp, end: pd.Timestamp, *, warmup_hours=50
):
    """Require every hour from the start of the warmup to the exclusive end."""
    warmup = start - pd.Timedelta(hours=warmup_hours)
    first_month = warmup.normalize().replace(day=1)
    last_month = (end - pd.Timedelta(hours=1)).normalize().replace(day=1)
    months = pd.date_range(first_month, last_month, freq="MS")
    jobs = [(cache, pair, month) for pair in PAIRS for month in months]
    by_pair = {pair: [] for pair in PAIRS}
    sources = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        for pair, rows, (endpoint, digest) in pool.map(
            lambda args: _chunk(*args), jobs
        ):
            by_pair[pair].extend(rows)
            sources[endpoint] = digest

    expected = pd.date_range(warmup, end, inclusive="left", freq="h")
    frames = {}
    for pair, rows in by_pair.items():
        frame = pd.DataFrame(rows, columns=COLUMNS)
        stamps = pd.to_numeric(frame["date"])
        if (stamps % HOUR_MS != 0).any():
            raise ValueError(f"{pair}: unaligned timestamp")
        frame["date"] = pd.to_datetime(stamps, unit="ms", utc=True)
        frame = frame.loc[(frame.date >= warmup) & (frame.date < end)].copy()
        frame.sort_values("date", inplace=True, ignore_index=True)
        if not pd.DatetimeIndex(frame.date).equals(expected):
            raise ValueError(f"{pair}: candle range has missing or duplicate hours")
        frame[COLUMNS[1:]] = frame[COLUMNS[1:]].astype(float)
        prices = frame[["open", "high", "low", "close"]]
        if (
            not np.isfinite(frame[COLUMNS[1:]].to_numpy()).all()
            or (prices <= 0).any().any()
            or (frame.volume < 0).any()
            or (frame.low > prices.min(axis=1)).any()
            or (frame.high < prices.max(axis=1)).any()
        ):
            raise ValueError(f"{pair}: invalid OHLCV values")
        frames[pair] = frame
    return frames, sources
