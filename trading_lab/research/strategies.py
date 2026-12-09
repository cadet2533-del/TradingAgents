"""Fixed strategy grids. Each row emits entry and exit signals on closed candles."""

import pandas as pd

# Labels, mechanism, and three economically plausible timescales or thresholds.
FAMILIES = {
    "sma": (
        "SMA crossover",
        "Trend via simple moving averages",
        ((12, 72), (24, 120), (48, 240)),
    ),
    "ema": (
        "EMA crossover",
        "Trend via exponentially weighted averages",
        ((12, 72), (24, 120), (48, 240)),
    ),
    "donchian": (
        "Donchian breakout",
        "Enter above the prior channel; exit at its shorter floor",
        ((48, 18), (96, 36), (168, 72)),
    ),
    "momentum": (
        "Time-series momentum",
        "Positive trailing return with a neutral exit",
        ((24, 0.01), (72, 0.025), (168, 0.05)),
    ),
    "rsi": (
        "RSI reversion",
        "Buy recovery from oversold levels; exit at neutral RSI",
        ((14, 25), (24, 30), (36, 35)),
    ),
    "bollinger": (
        "Bollinger reversion",
        "Buy a close back inside the lower band; exit at the mean",
        ((24, 1.8), (48, 2.0), (72, 2.2)),
    ),
    "keltner": (
        "Keltner breakout",
        "Enter beyond an EMA plus true range; exit below the EMA",
        ((24, 1.8), (48, 2.0), (72, 2.3)),
    ),
    "macd": (
        "MACD histogram",
        "Trend acceleration via separation from its signal line",
        ((12, 26, 9), (24, 52, 18), (36, 78, 27)),
    ),
    "volume": (
        "Volume-confirmed breakout",
        "Require elevated volume on a break of prior highs",
        ((36, 1.2), (72, 1.5), (144, 1.8)),
    ),
    "dip": (
        "Trend pullback",
        "Buy short-term recovery when the broader trend is positive",
        ((72, 12, 35), (120, 24, 38), (240, 36, 42)),
    ),
    "relative": (
        "Relative momentum",
        "Own the strongest of the three rising markets; exit upon loss of leadership",
        ((48,), (96,), (192,)),
    ),
}
COMPARATOR = (24, 120)


def ema(series, length):
    return series.ewm(span=length, min_periods=length, adjust=False).mean()


def above(series, level):
    delta = series - level
    return (delta > 0) & (delta.shift() <= 0)


def below(series, level):
    return above(-series, -level)


def rsi(close, period):
    delta = close.diff()
    gains = (
        delta.clip(lower=0)
        .ewm(alpha=1 / period, min_periods=period, adjust=False)
        .mean()
    )
    losses = (
        -delta.clip(upper=0)
        .ewm(alpha=1 / period, min_periods=period, adjust=False)
        .mean()
    )
    return 100 * gains / (gains + losses)


def single(family, frame, params):
    close, high, low, volume = frame.close, frame.high, frame.low, frame.volume
    length = params[0]
    if family in {"sma", "ema"}:
        moving = ema if family == "ema" else lambda s, n: s.rolling(n).mean()
        fast, slow = moving(close, length), moving(close, params[1])
        return above(fast, slow), below(fast, slow)
    if family == "donchian":
        ceiling = high.shift().rolling(length).max()
        floor = low.shift().rolling(params[1]).min()
        return close > ceiling, close < floor
    if family == "momentum":
        change = close.pct_change(length)
        return above(change, params[1]), below(change, 0)
    if family == "rsi":
        strength = rsi(close, length)
        return above(strength, params[1]), strength >= 50
    if family == "bollinger":
        mean = close.rolling(length).mean()
        band = mean - params[1] * close.rolling(length).std()
        return above(close, band), close >= mean
    if family == "keltner":
        prev = close.shift()
        atr = pd.concat(
            [high - low, (high - prev).abs(), (low - prev).abs()], axis=1
        ).max(axis=1)
        mid = ema(close, length)
        return above(close, mid + params[1] * ema(atr, length)), close < mid
    if family == "macd":
        delta = ema(close, length) - ema(close, params[1])
        line = ema(delta, params[2])
        return above(delta, line), below(delta, line)
    if family == "volume":
        ceiling = high.shift().rolling(length).max()
        typical = volume.shift().rolling(length).median()
        return (close > ceiling) & (volume >= params[1] * typical), close < ema(
            close, length // 2
        )
    if family == "dip":
        strength = rsi(close, params[1])
        trend = ema(close, length)
        return (close > trend) & above(strength, params[2]), (close < trend) | (
            strength >= 65
        )
    raise ValueError(f"Unknown strategy family {family}")


def build_signals(family, frames, params):
    if family in {"ema_fixed", "ai"}:
        return {
            pair: (
                ema(frame.close, params[0]) > ema(frame.close, params[1]),
                ema(frame.close, params[0]) < ema(frame.close, params[1]),
            )
            for pair, frame in frames.items()
        }
    if family == "relative":
        returns = pd.DataFrame(
            {pair: frame.close.pct_change(params[0]) for pair, frame in frames.items()}
        )
        winners = returns.rank(axis=1, method="first", ascending=False) == 1
        longs = winners & (returns > 0)
        return {pair: (longs[pair], ~longs[pair]) for pair in frames}
    return {pair: single(family, frame, params) for pair, frame in frames.items()}
