"""Read only the preregistered December 2026 UTC prefix and its November warm-up."""

import argparse
import hashlib
import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode

import numpy as np
import pandas as pd
from trading_lab.futures.archive import (
    BASE,
    CACHE,
    atomic,
    fetch_archive,
    get,
    minute,
    paths,
    read_archive,
)
from trading_lab.g1_cycle.market import Market, PRIOR
from .develop import dump
from .episodes import reconstruct
from .portfolio import simulate
from .statistics import forecasts, summarize

SYMBOLS = ("BTCUSDT", "ETHUSDT")
START = "2026-12-01"
END = "2026-12-10"
WARM = "2026-11-01"
DAILY = BASE.removesuffix("monthly") + "daily"
ORIGIN = minute(WARM)


def daily(cache, relative):
    url = f"{DAILY}/{relative}"
    expected = get(url + ".CHECKSUM", 1024).decode().split()[0].lower()
    file = cache / "selloff-daily" / relative
    body = file.read_bytes() if file.exists() else None
    if body is None or hashlib.sha256(body).hexdigest() != expected:
        body = get(url, 4_000_000)
    if hashlib.sha256(body).hexdigest() != expected:
        raise ValueError("Binance daily checksum mismatch: " + relative)
    if not file.exists():
        atomic(file, body)
    return file, expected


def read_prices(path, first, last):
    raw = read_archive(path, [0, 1, 2, 3, 4, 5, 8, 9])
    t = raw[:, 0]
    values = raw[:, 1:]
    o, h, low, c, v, nt, buy = values.T
    if (
        not np.array_equal(t, np.arange(first, last, dtype=np.int64) * 60000)
        or not np.isfinite(raw[:, :6]).all()
        or np.any(low <= 0)
        or np.any(low > np.minimum(o, c))
        or np.any(h < np.maximum(o, c))
        or np.any(v < 0)
    ):
        raise ValueError("Incomplete or invalid minute data: " + str(path))
    bad = (
        ~np.isfinite(nt + buy) | (nt < 0) | (nt % 1 != 0) | (buy < 0) | (buy > v + 1e-8)
    )
    values[bad, 5:] = np.nan
    return values


def load_funding(symbol, days):
    start, end = minute(START) * 60000, minute(days[-1] + pd.Timedelta(days=1)) * 60000
    # The current-month object may already contain the required prefix. Read only
    # funding from December, never prices or any reserved-year object.
    relative = f"fundingRate/{symbol}/{symbol}-fundingRate-2026-12.zip"
    try:
        sha = fetch_archive(CACHE, relative)
        raw = read_archive(CACHE / relative, [0, 2])
        data = [(int(t), float(rate)) for t, rate in raw if start <= t < end]
        if not data or data[-1][0] < end - 8 * 3600000 - 60000:
            raise ValueError("December monthly object has insufficient prefix")
        evidence = {"monthly_url": f"{BASE}/{relative}", "sha256": sha, "rows": data}
    except (OSError, ValueError) as monthly_error:
        url = "https://fapi.binance.com/fapi/v1/fundingRate?" + urlencode(
            dict(symbol=symbol, startTime=start, endTime=end - 1, limit=1000)
        )
        try:
            body = get(url, 1000000)
            rows = json.loads(body)
            if (
                not isinstance(rows, list)
                or not rows
                or any(r["symbol"] != symbol for r in rows)
            ):
                raise ValueError("missing symbol data")
            data = [(int(r["fundingTime"]), float(r["fundingRate"])) for r in rows]
            evidence = {
                "url": url,
                "sha256": hashlib.sha256(body).hexdigest(),
                "rows": data,
            }
        except (OSError, ValueError, TypeError, KeyError) as api_error:
            data = []
            archives = {}
            try:
                for day in days:
                    file, sha = daily(
                        CACHE,
                        f"fundingRate/{symbol}/{symbol}-fundingRate-{day:%Y-%m-%d}.zip",
                    )
                    archives[file.name] = sha
                    data.extend(
                        (int(t), float(r)) for t, r in read_archive(file, [0, 2])
                    )
                evidence = {"daily_sha256": archives, "rows": data}
            except (OSError, ValueError) as daily_error:
                raise RuntimeError(
                    f"{symbol} funding: monthly {monthly_error}; official API {api_error}; daily {daily_error}"
                ) from daily_error
    stamps = np.array([v[0] for v in data], np.int64)
    rates = np.array([v[1] for v in data])
    gap = np.diff(np.r_[start, stamps, end])
    if (
        len(stamps) == 0
        or np.any(np.diff(stamps) <= 0)
        or stamps[0] < start
        or stamps[-1] >= end
        or np.max(gap) > 8 * 3600000 + 60000
        or not np.isfinite(rates).all()
        or np.any(abs(rates) >= 1)
    ):
        raise ValueError("Incomplete or invalid funding schedule " + symbol)
    return stamps, rates, evidence


def market_data_mirror(symbol, days, november):
    # Independently published data accepted only if it reconciles with archived
    # Binance settlements in a known three-day overlap, at the exact millisecond.
    first = pd.Timestamp(START, tz="UTC")
    last = days[-1].tz_localize("UTC") + pd.Timedelta(days=1)
    overlap = first - pd.Timedelta(days=3)
    params = dict(
        markets=f"binance-{symbol}-future",
        start_time=overlap.isoformat(),
        end_time=(last - pd.Timedelta(milliseconds=1)).isoformat(),
        page_size=1000,
    )
    url = (
        "https://community-api.coinmetrics.io/v4/timeseries/market-funding-rates?"
        + urlencode(params)
    )
    body = get(url, 2_000_000)
    response = json.loads(body)
    raw = response["data"]
    if response.get("next_page_token") or not isinstance(raw, list) or not raw:
        raise ValueError("missing or truncated Binance observations")
    data = [
        (int(pd.Timestamp(r["time"]).timestamp() * 1000 + 0.5), float(r["rate"]))
        for r in raw
        if r["market"] == params["markets"]
    ]
    begin = int(first.timestamp() * 1000)
    end = int(last.timestamp() * 1000)
    ref = [
        (int(t), float(rate)) for t, rate in november if t >= overlap.timestamp() * 1000
    ]
    seen = [r for r in data if r[0] < begin]
    if (
        len(ref) < 6
        or len(ref) != len(seen)
        or not np.array_equal(np.array(ref)[:, 0], np.array(seen)[:, 0])
        or not np.allclose(
            np.array(ref)[:, 1], np.array(seen)[:, 1], rtol=0, atol=1e-12
        )
    ):
        raise ValueError("independent source fails Binance overlap reconciliation")
    used = [r for r in data if begin <= r[0] < end]
    stamps = np.array([r[0] for r in used], np.int64)
    rates = np.array([r[1] for r in used])
    gap = np.diff(np.r_[begin, stamps, end])
    if (
        not used
        or not np.isfinite(rates).all()
        or np.any(abs(rates) >= 1)
        or np.any(np.diff(stamps) <= 0)
        or gap.max() > 8 * 3600000 + 60000
    ):
        raise ValueError("incomplete independent funding series")
    return (
        stamps,
        rates,
        dict(
            url=url,
            sha256=hashlib.sha256(body).hexdigest(),
            matched_november=len(ref),
            rows=used,
        ),
    )


def load():
    cache = CACHE
    g0 = json.loads(PRIOR.read_text())["archive_sha256"]
    prices = [[], []]
    history = []
    manifest = {"warmup_archive_sha256": {}, "days": [], "funding": {}}
    month = pd.Timestamp(WARM)
    for i, symbol in enumerate(SYMBOLS):
        candle, fund = paths(symbol, month)
        for path in (candle, fund):
            sha = fetch_archive(cache, path)
            if g0[path] != sha:
                raise ValueError("Unrecognized warm-up archive")
            manifest["warmup_archive_sha256"][path] = sha
        prices[i].append(read_prices(cache / candle, ORIGIN, minute(START)))
        history.append(read_archive(cache / fund, [0, 2]))
    days = []
    for day in pd.date_range(START, END, freq="D", inclusive="left"):
        pair = []
        hashes = {}
        try:
            for symbol in SYMBOLS:
                path = f"klines/{symbol}/1m/{symbol}-1m-{day:%Y-%m-%d}.zip"
                file, sha = daily(cache, path)
                pair.append(read_prices(file, minute(day), minute(day) + 1440))
                hashes[path] = sha
        except HTTPError as exc:
            if exc.code != 404:
                raise
            manifest["first_unavailable_day"] = str(day.date())
            break
        for i in range(2):
            prices[i].append(pair[i])
        manifest["days"].append(hashes)
        days.append(day)
    if not days:
        raise RuntimeError("No verified December OHLCV prefix for both markets")
    markets = []
    for i, symbol in enumerate(SYMBOLS):
        try:
            stamps, rates, evidence = load_funding(symbol, days)
        except (OSError, ValueError, RuntimeError) as direct:
            try:
                stamps, rates, evidence = market_data_mirror(symbol, days, history[i])
            except (OSError, ValueError, KeyError, TypeError) as mirror:
                evidence = {
                    "missing": True,
                    "detail": f"{direct}; Coin Metrics: {mirror}",
                }
                stamps, rates = np.array([], np.int64), np.array([], float)
        manifest["funding"][symbol] = evidence
        markets.append(
            Market.from_arrays(
                np.concatenate(prices[i]),
                np.r_[history[i][:, 0].astype(np.int64), stamps] - ORIGIN * 60000,
                np.r_[history[i][:, 1], rates],
            )
        )
    manifest["end_exclusive"] = (days[-1] + pd.Timedelta(days=1)).date().isoformat()
    return markets, manifest


def run(folder):
    folder.mkdir(parents=True, exist_ok=True)
    meta = dict(
        commit=os.getenv("GITHUB_SHA"),
        ci=os.getenv("GITHUB_RUN_ID"),
        start=START,
        end_exclusive=END,
    )
    try:
        markets, manifest = load()
    except (OSError, ValueError, RuntimeError) as exc:
        dump(folder / "control.json", dict(meta, status="BLOCKED", reason=str(exc)))
        return
    if any(v.get("missing") for v in manifest["funding"].values()):
        from .bounded import certified

        partial = certified(markets, ORIGIN, minute(START) - ORIGIN)
        dump(
            folder / "control.json",
            dict(
                meta,
                status="PARTIAL",
                sources=manifest,
                partial=partial,
                reason="Funding coverage unavailable. Full-window portfolio cannot be reconciled.",
            ),
        )
        return
    rows, funnel = reconstruct(
        markets, ORIGIN, [len(markets[0].data)], minute(START) - ORIGIN
    )
    hist = Path("trading_lab/results/selloff/historical-episodes.jsonl")
    train = [
        v
        for line in hist.read_text().splitlines()
        if (v := json.loads(line))["utc"] < "2025"
    ]
    summary = summarize(rows)
    dump(
        folder / "control.json",
        dict(
            meta,
            status="MEASURED",
            sources=manifest,
            funnel=funnel,
            summary=summary,
            brier=forecasts(train, rows),
            base=simulate(markets, rows, ORIGIN),
            stress=simulate(markets, rows, ORIGIN, 2),
            episodes=rows,
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    run(p.parse_args().out)
