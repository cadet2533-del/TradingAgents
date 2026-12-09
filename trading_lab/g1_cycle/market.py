"""Pinned historical market data, causal event definitions and unit-notional outcomes."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np
import pandas as pd

from trading_lab.futures.archive import (
    CACHE,
    END,
    START,
    fetch_archive,
    minute,
    paths,
    read_archive,
)
from trading_lab.futures.features import bars_for

ORIGIN = minute(START)
LENGTH = minute(END) - ORIGIN
PRIOR = Path("trading_lab/results/futures/manifest.json")
INVENTORY = Path("trading_lab/results/g1_cycle/sources.json")


@dataclass
class Market:
    data: np.ndarray
    funding_ms: np.ndarray
    cum_funding: np.ndarray
    missing: np.ndarray

    @classmethod
    def from_arrays(cls, data, funding_ms, rates):
        missing = np.r_[0, np.cumsum(~np.isfinite(data[:, 0]))]
        mark = data[funding_ms // 60_000, 0]
        if not np.isfinite(mark).all() or np.any(np.diff(funding_ms) <= 0):
            raise ValueError(
                "Missing funding mark or repeated/unsorted funding timestamp"
            )
        return cls(data, funding_ms, np.r_[0.0, np.cumsum(mark * rates)], missing)


def load_market(symbol, cache=CACHE):
    g0 = json.loads(PRIOR.read_text())["archive_sha256"]
    months = pd.date_range(START, END, freq="MS", inclusive="left")
    files = [p for month in months for p in paths(symbol, month)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        verified = dict(
            zip(files, pool.map(lambda p: fetch_archive(cache, p), files), strict=True)
        )
    if any(sha != g0[p] for p, sha in verified.items()):
        raise ValueError(f"{symbol} differs from accepted G0 manifest")
    data = np.full((LENGTH, 7), np.nan)
    stamps, rates, coverage = [], [], []
    for month in months:
        first = minute(month) - ORIGIN
        end = minute(month + pd.offsets.MonthBegin()) - ORIGIN
        candles, funding = paths(symbol, month)
        raw = read_archive(cache / candles, [0, 1, 2, 3, 4, 5, 8, 9])
        stamp = raw[:, 0].astype(np.int64)
        t = stamp // 60_000 - ORIGIN
        if (
            np.any(stamp % 60_000)
            or np.any(np.diff(t) <= 0)
            or not (first <= t[0] <= t[-1] < end)
            or len(t) / (end - first) < 0.999
        ):
            raise ValueError(f"Invalid USD-M grid: {candles}")
        # These exact ZIPs have already passed G0 OHLC checks. Recheck the fields used for flow.
        values = raw[:, 1:]
        bad = (
            ~np.isfinite(values[:, 5:]).all(axis=1)
            | (values[:, 6] < 0)
            | (values[:, 6] > values[:, 4] + 1e-8)
            | (values[:, 5] < 0)
            | (values[:, 5] % 1 != 0)
        )
        values[bad, 5:] = np.nan
        data[t] = values
        fund = read_archive(cache / funding, [0, 1, 2])
        ms = fund[:, 0].astype(np.int64) - ORIGIN * 60_000
        if (
            np.any(ms < first * 60_000)
            or np.any(ms >= end * 60_000)
            or not np.isfinite(fund).all()
        ):
            raise ValueError(f"Invalid funding archive: {funding}")
        stamps.append(ms)
        rates.append(fund[:, 2])
        coverage.append(
            dict(
                month=month.strftime("%Y-%m"),
                minutes=len(t),
                expected=end - first,
                invalid_flow_rows=int(bad.sum()),
                funding_events=len(fund),
            )
        )
    return Market.from_arrays(data, np.concatenate(stamps), np.concatenate(rates)), {
        "sha256": verified,
        "coverage": coverage,
    }


def bar_inputs(market):
    bars = bars_for(market.data, 5)
    r = np.log(bars.close).diff()
    v = bars.volume
    return pd.DataFrame(
        dict(
            r=r,
            vol=r.shift().rolling(288).std().replace(0, np.nan),
            imbalance=2 * bars.taker / v.where(v > 0) - 1,
            high_volume=v > v.shift().rolling(288).quantile(0.90),
        )
    )


def signals(btc, target):
    a, f = btc, target
    rb, r = a.r, f.r
    ib = f.imbalance
    beta = r.shift().rolling(2016).cov(rb.shift()) / rb.shift().rolling(2016).var()
    lead = (
        beta.between(0.25, 3)
        & (rb.abs() >= np.maximum(3 * a.vol, 0.003))
        & (r.abs() <= 0.25 * beta * rb.abs())
    )
    absorb = f.high_volume & (ib.abs() >= 0.55) & (r.abs() <= 0.35 * f.vol)
    side = np.sign(ib)
    persistent = (
        f.high_volume
        & (ib.abs().rolling(3).min() >= 0.35)
        & (side == side.shift(1))
        & (side == side.shift(2))
        & (side * r >= 1.5 * f.vol)
    )
    return {
        name: np.where(mask, direction, 0).astype(np.int8)
        for name, mask, direction in (
            ("btc_lead", lead, np.sign(rb)),
            ("absorption", absorb, -side),
            ("persistent_flow", persistent, side),
        )
    }


def event_signals(market, decision, release):
    if np.any(release % 5):
        raise ValueError("FOMC release outside a five-minute boundary")
    idx = np.searchsorted(release, decision, side="right") - 1
    age = np.full(len(decision), -1)
    available = idx >= 0
    age[available] = decision[available] - release[idx[available]]
    mask = age == 5
    t = decision[mask]
    valid = market.missing[t] == market.missing[t - 5]
    reaction = np.zeros(len(decision), np.int8)
    reaction[np.flatnonzero(mask)[valid]] = np.sign(
        market.data[t[valid] - 1, 3] - market.data[t[valid] - 5, 0]
    )
    return reaction, (age >= 5) & (age <= 60), idx


@dataclass
class Scenario:
    gross: np.ndarray
    funding_cost: np.ndarray
    fee: np.ndarray
    spread: np.ndarray
    slip: np.ndarray
    net: np.ndarray
    raw: np.ndarray


def outcome(market, entry, horizon, side, multiplier=1):
    """All values in bp of opening notional. Funding at entry excluded, at exit included."""
    end = entry + horizon
    price = market.data[:, 0]
    ratio = price[end] / price[entry]
    left = np.searchsorted(market.funding_ms, entry * 60_000, side="right")
    right = np.searchsorted(market.funding_ms, end * 60_000, side="right")
    funding = (
        10_000.0
        * side
        * (market.cum_funding[right] - market.cum_funding[left])
        / price[entry]
    )
    raw = 10_000 * (ratio - 1)
    spread = multiplier * (1 + ratio)
    slip = 2 * spread
    adverse = multiplier * 3 / 10_000
    fee = 5 * multiplier * ((1 + side * adverse) + ratio * (1 - side * adverse))
    gross = side * raw
    return Scenario(
        gross, funding, fee, spread, slip, gross - funding - fee - spread - slip, raw
    )
