"""Causal OHLCV bars, chart patterns and execution-aligned labels."""

import numpy as np
import pandas as pd

from trading_lab.futures.archive import COLUMNS

WIDTHS = (1, 3, 5, 15, 30)
EXTRA_HORIZONS = (1, 3, 5, 15, 30, 60, 240)
NAMES = {
    "engulf": "Body engulfing",
    "pin": "Pin-bar wick rejection",
    "inside": "Inside-bar range break",
    "outside": "Outside-bar continuation",
    "streak": "Three-candle continuation",
    "exhaust": "Three-candle exhaustion reversal",
    "burst": "High-volume body impulse",
    "thin": "Low-volume pullback reversal",
    "channel": "Close beyond the prior channel",
    "failed": "False channel break and re-entry",
    "momentum": "Volatility-adjusted acceleration",
    "expansion": "Directional range expansion",
}
FEATURES = (
    "body",
    "upper",
    "lower",
    "position",
    "range_pct",
    "relative_range",
    "relative_volume",
    "ret1",
    "ret3",
    "ret8",
    "ret20",
    "vol20",
    "trend",
    "dist_high",
    "dist_low",
    "prior_body",
    "prior_ret",
    "market_ret3",
    "market_ret20",
    "taker_ratio",
    "trade_intensity",
    "hour_sin",
    "hour_cos",
)


def bars_for(prices, width):
    block = prices[: len(prices) // width * width].reshape(-1, width, prices.shape[1])
    result = np.column_stack(
        (
            block[:, 0, 0],
            np.max(block[:, :, 1], axis=1),
            np.min(block[:, :, 2], axis=1),
            block[:, -1, 3],
            np.sum(block[:, :, 4], axis=1),
            np.sum(block[:, :, 5], axis=1),
            np.sum(block[:, :, 6], axis=1),
        )
    )
    result[~np.isfinite(block[:, :, 0]).all(axis=1)] = np.nan
    return pd.DataFrame(result, columns=COLUMNS)


def construct(bars, market_ret3, market_ret20, width):
    o, h, l, c, volume = (
        bars[key] for key in ("open", "high", "low", "close", "volume")
    )
    spread = (h - l).replace(0, np.nan)
    signed_body = c - o
    upper = (h - np.maximum(o, c)) / spread
    lower = (np.minimum(o, c) - l) / spread
    body = signed_body / spread
    position = (c - l) / spread
    relative_volume = volume / volume.shift().rolling(20).median().replace(0, np.nan)
    taker_ratio = bars.taker / volume.replace(0, np.nan)
    trade_intensity = bars.trades / bars.trades.shift().rolling(20).median().replace(
        0, np.nan
    )
    relative_range = spread / spread.shift().rolling(20).median().replace(0, np.nan)
    ceiling, floor = h.shift().rolling(20).max(), l.shift().rolling(20).min()
    ret1, ret3, ret8, ret20 = (c.pct_change(i, fill_method=None) for i in (1, 3, 8, 20))
    vol20 = ret1.shift().rolling(20).std().replace(0, np.nan)
    trend = c / c.rolling(20).mean() - 1
    inside = (h.shift() < h.shift(2)) & (l.shift() > l.shift(2))
    outside = (h > h.shift()) & (l < l.shift())
    rising = (body > 0) & (ret1 > 0)
    falling = (body < 0) & (ret1 < 0)
    triples = lambda side: (
        side & side.shift(1, fill_value=False) & side.shift(2, fill_value=False)
    )
    patterns = {
        "engulf": (
            (body > 0.15) & (body.shift() < 0) & (o <= c.shift()) & (c >= o.shift()),
            (body < -0.15) & (body.shift() > 0) & (o >= c.shift()) & (c <= o.shift()),
        ),
        "pin": (
            (lower > 2 * body.abs()) & (lower > 0.5) & (position > 0.65),
            (upper > 2 * body.abs()) & (upper > 0.5) & (position < 0.35),
        ),
        "inside": (inside & (c > h.shift(2)), inside & (c < l.shift(2))),
        "outside": (
            outside & (position > 0.75) & (body > 0),
            outside & (position < 0.25) & (body < 0),
        ),
        "streak": (triples(rising), triples(falling)),
        "exhaust": (
            triples(falling).shift(1, fill_value=False) & (body > 0.4),
            triples(rising).shift(1, fill_value=False) & (body < -0.4),
        ),
        "burst": (
            (relative_volume >= 2) & (body > 0.65) & (taker_ratio >= 0.60),
            (relative_volume >= 2) & (body < -0.65) & (taker_ratio <= 0.40),
        ),
        "thin": (
            (relative_volume <= 0.65) & (ret3.shift() < 0) & (body > 0.3),
            (relative_volume <= 0.65) & (ret3.shift() > 0) & (body < -0.3),
        ),
        "channel": (c > ceiling, c < floor),
        "failed": (
            (l < floor) & (c > floor) & (body > 0),
            (h > ceiling) & (c < ceiling) & (body < 0),
        ),
        "momentum": (
            (ret3 > 2 * vol20) & (ret1 > 0.75 * vol20),
            (ret3 < -2 * vol20) & (ret1 < -0.75 * vol20),
        ),
        "expansion": (
            (relative_range > 2) & (position > 0.8) & (trend > 0),
            (relative_range > 2) & (position < 0.2) & (trend < 0),
        ),
    }
    # Consecutive complete bins are required even for patterns with shorter lookbacks.
    complete = c.notna().rolling(21).sum() == 21
    masks = {
        k: (np.asarray(long & complete), np.asarray(short & complete))
        for k, (long, short) in patterns.items()
    }
    angle = np.arange(len(c)) * width % 1440 * (2 * np.pi / 1440)
    values = np.column_stack(
        (
            body,
            upper,
            lower,
            position,
            spread / c,
            relative_range,
            relative_volume,
            ret1,
            ret3,
            ret8,
            ret20,
            vol20,
            trend,
            c / ceiling - 1,
            c / floor - 1,
            body.shift(),
            ret1.shift(),
            market_ret3,
            market_ret20,
            taker_ratio,
            trade_intensity,
            np.sin(angle),
            np.cos(angle),
        )
    ).astype(np.float32)
    values[~complete.to_numpy()] = np.nan
    return masks, values


def inputs(prices, width):
    bars = [bars_for(market, width) for market in prices]
    common = pd.DataFrame({i: frame["close"] for i, frame in enumerate(bars)})
    market3 = common.pct_change(3, fill_method=None).median(axis=1, skipna=False)
    market20 = common.pct_change(20, fill_method=None).median(axis=1, skipna=False)
    patterns, features = zip(
        *(construct(frame, market3, market20, width) for frame in bars), strict=True
    )
    return bars, patterns, features


def alignment(prices, rates, width, horizon):
    count = prices.shape[1] // width
    entries = width * (1 + np.arange(count, dtype=np.int64))
    exits = entries + horizon
    returns, funding = (
        np.full((len(prices), count), np.nan, np.float32) for _ in range(2)
    )
    valid_end = exits < prices.shape[1]
    first, last = entries[valid_end], exits[valid_end]
    for i, market in enumerate(prices):
        opened = market[:, 0]
        missing = np.concatenate(([0], np.cumsum(~np.isfinite(opened))))
        valid = missing[last + 1] == missing[first]
        ix = np.flatnonzero(valid)
        returns[i, ix] = opened[last[ix]] / opened[first[ix]] - 1
        amt = np.where(np.isfinite(opened), rates[i] * opened, 0)
        cum = np.cumsum(amt)
        funding[i, ix] = (cum[last[ix]] - cum[first[ix]]) / opened[first[ix]]
    return entries, exits, returns, funding


def excursions(prices, entries, exits):
    highs, lows = (
        np.full((len(prices), len(entries)), np.nan, np.float32) for _ in range(2)
    )
    available = exits < prices.shape[1]
    h = int(exits[0] - entries[0])
    start, stop = entries[available], exits[available] - 1
    for i, market in enumerate(prices):
        hi = pd.Series(market[:, 1], copy=False).rolling(h).max().to_numpy()[stop]
        lo = pd.Series(market[:, 2], copy=False).rolling(h).min().to_numpy()[stop]
        highs[i, available] = hi / market[start, 0] - 1
        lows[i, available] = lo / market[start, 0] - 1
    return highs, lows
