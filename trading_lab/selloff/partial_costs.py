"""Reprice only certified trades from the already published control manifest."""

import argparse
import hashlib
import json
from pathlib import Path
import os
import numpy as np
import pandas as pd
from trading_lab.futures.archive import CACHE, minute
from trading_lab.g1_cycle.market import Market
from .december import SYMBOLS, daily, read_prices
from .develop import dump
from .portfolio import simulate


def run(folder):
    p = Path("trading_lab/results/selloff/control.json")
    source = json.loads(p.read_text())
    assert source["status"] == "PARTIAL"
    rows = source["partial"]["episodes"]
    hashes = {k: v for day in source["sources"]["days"] for k, v in day.items()}
    out = []
    for r in rows:
        stamp = pd.Timestamp(r["utc"]).tz_convert(None)
        dates = pd.date_range(
            stamp.normalize(), (stamp + pd.Timedelta(minutes=32)).normalize(), freq="D"
        )
        markets = []
        origin = minute(dates[0])
        local = dict(r, t=minute(stamp) - origin)
        for sym in SYMBOLS:
            bars = []
            for day in dates:
                k = f"klines/{sym}/1m/{sym}-1m-{day:%Y-%m-%d}.zip"
                expected = hashes[k]
                file, sha = daily(CACHE, k)
                if expected != sha:
                    raise ValueError("Sealed candle archive changed")
                bars.append(read_prices(file, minute(day), minute(day) + 1440))
            markets.append(
                Market.from_arrays(
                    np.concatenate(bars), np.array([], int), np.array([])
                )
            )
        actual = [
            (m.data[local["t"] + 31, 0] / m.data[local["t"] + 1, 0] - 1) * 10000
            for m in markets
        ]
        np.testing.assert_allclose(actual, [r["btc_bp"], r["eth_bp"]])
        out.append(
            dict(
                utc=r["utc"],
                flow=r["flow"],
                base=simulate(markets, [local], origin, before_funding=True),
                stress=simulate(markets, [local], origin, 2, before_funding=True),
            )
        )
    folder.mkdir(parents=True, exist_ok=True)
    dump(
        folder / "isolated.json",
        dict(
            ci=os.getenv("GITHUB_RUN_ID"),
            code=os.getenv("GITHUB_SHA"),
            source_sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
            scope="Each certified event separately, with 10000 USDT fresh capital. Funding unverified. Full-window net and drawdown unavailable.",
            events=out,
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    run(p.parse_args().out)
