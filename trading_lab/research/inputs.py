"""Construct blinded monthly model briefs using only candles already closed."""

import argparse
import json
from pathlib import Path

import pandas as pd

from trading_lab.data import atomic_write, load_candles

START = pd.Timestamp("2025-01-01", tz="UTC")
BOUNDARIES = tuple(
    pd.Timestamp(day, tz="UTC")
    for day in (
        "2026-01-01",
        "2026-04-01",
        "2026-07-01",
        "2026-10-01",
        "2026-12-01",
    )
)
WARMUP = 480
DEFAULT_CACHE = Path("trading_lab/runs/cache")


def briefs(frames):
    rows = []
    for stamp in pd.date_range(START, BOUNDARIES[-1], inclusive="left", freq="MS"):
        markets = []
        for label, frame in zip("ABC", frames.values(), strict=True):
            close = frame.loc[frame.date < stamp, "close"].tail(169)
            daily = close.iloc[::24]
            maximum = daily.cummax()
            markets.append(
                {
                    "market": label,
                    "1d_return_pct": round(
                        100 * (close.iloc[-1] / close.iloc[-25] - 1), 2
                    ),
                    "7d_return_pct": round(
                        100 * (daily.iloc[-1] / daily.iloc[0] - 1), 2
                    ),
                    "7d_daily_vol_pct": round(100 * daily.pct_change().std(ddof=0), 2),
                    "7d_drawdown_pct": round(100 * (1 - (daily / maximum).min()), 2),
                }
            )
        rows.append({"as_of": stamp.isoformat(), "markets": markets})
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, default=Path("trading_lab/runs/agent-inputs.json")
    )
    args = parser.parse_args()
    frames, _ = load_candles(DEFAULT_CACHE, START, BOUNDARIES[-1], warmup_hours=WARMUP)
    atomic_write(args.out, json.dumps(briefs(frames), allow_nan=False).encode())
