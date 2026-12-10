import argparse
import json
import os
from pathlib import Path
from trading_lab.discovery.observations import CUTS
from trading_lab.g1_cycle.market import ORIGIN, load_market
from .episodes import reconstruct
from .portfolio import simulate
from .statistics import forecasts, summarize


def dump(file, data):
    file.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def run(folder):
    markets = [load_market(s)[0] for s in ("BTCUSDT", "ETHUSDT")]
    rows, funnel = reconstruct(markets, ORIGIN, CUTS[1:], 0)
    if funnel["original_state0_rows"] != 7164:
        raise ValueError(f"Original state count mismatch: {funnel}")
    training = [r for r in rows if r["utc"] < "2025"]
    stability = [r for r in rows if r["utc"] >= "2025"]
    periods = {
        "all": rows,
        "2023-24": training,
        "2025": [r for r in rows if r["utc"].startswith("2025")],
        "2026-01_to_11": [r for r in rows if r["utc"].startswith("2026")],
    }
    folder.mkdir(parents=True, exist_ok=True)
    dump(
        folder / "history.json",
        dict(
            commit=os.getenv("GITHUB_SHA"),
            ci=os.getenv("GITHUB_RUN_ID"),
            funnel=funnel,
            periods={k: summarize(v) for k, v in periods.items()},
            brier_2025_to_2026_11=forecasts(training, stability),
            base=simulate(markets, rows, ORIGIN),
            stress=simulate(markets, rows, ORIGIN, 2),
        ),
    )
    with (folder / "historical-episodes.jsonl").open("w") as stream:
        for r in rows:
            stream.write(json.dumps(r, allow_nan=False) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    run(p.parse_args().out)
