"""Run predeclared Binance futures research against verified official data."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

from trading_lab.futures.archive import (CACHE, END, START, SYMBOLS, TRAIN_END, VALID_END, atomic,
                                         fetch_all, load, minute)
from trading_lab.futures.chart_agent import audit
from trading_lab.futures.features import EXTRA_HORIZONS, NAMES, WIDTHS, alignment, excursions, inputs
from trading_lab.futures.models import CUTS, fit_predict, votes_for
from trading_lab.futures.replay import FEE, SLIP, metrics
from trading_lab.futures.statistics import adjust, event_stats

SPLITS = {"train": (START, TRAIN_END), "validation": (TRAIN_END, VALID_END), "holdout": (VALID_END, END)}
ORIGIN = minute(START)
OFFSETS = {label: (minute(lo) - ORIGIN, minute(hi) - ORIGIN) for label, (lo, hi) in SPLITS.items()}
OUTPUT = Path("trading_lab/results/futures")


def sample_masks(entries, exits):
    # Purge the label horizon at every split edge and apply one full label-horizon
    # embargo at each start, including for fixed-horizon descriptive diagnostics.
    return {key: (entries >= lo + (exits[0] - entries[0])) & (exits < hi)
            for key, (lo, hi) in OFFSETS.items()}


def split_metrics(prices, rates, votes, width, hold, split, **kwargs):
    lo, hi = OFFSETS[split]
    return metrics(prices, rates, votes, width, lo, hi, hold, SPLITS[split][0], SYMBOLS, **kwargs)


def compare(prices, rates, votes, width):
    hold = 3 * width
    return {
        "validation": split_metrics(prices, rates, votes, width, hold, "validation"),
        "holdout": split_metrics(prices, rates, votes, width, hold, "holdout"),
        "stress": split_metrics(prices, rates, votes, width, hold, "holdout", stress=True),
    }


def segmented(matrix, entries, exits, mask, rates, signal, direction, width, label, ranges):
    lo, hi = OFFSETS[label]
    ix = slice(max(0, lo // width - 1), min(len(entries), hi // width))
    subset = matrix[:, ix]
    fund = rates[:, ix]
    week = np.maximum(0, (entries[ix] - lo) // (7 * 1440)).astype(np.int32)
    result = event_stats(subset, signal[:, ix], mask[ix], direction,
                         fund_return=fund, fee=FEE, slip=SLIP, weeks=week)
    result["symbols"] = dict(zip(SYMBOLS, result["symbols"], strict=True))
    if ranges:
        selected = signal[:, ix] & mask[ix] & np.isfinite(subset)
        highs, lows = (values[:, ix][selected] for values in ranges)
        favorable, adverse = (highs, lows) if direction > 0 else (-lows, -highs)
        result["mean_mfe"] = float(favorable.mean()) if len(favorable) else None
        result["mean_mae"] = float(adverse.mean()) if len(adverse) else None
    return result


def segment_market_coverage(prices):
    return {symbol: {label: float(np.isfinite(prices[i, lo:hi, 0]).mean())
                     for label, (lo, hi) in OFFSETS.items()}
            for i, symbol in enumerate(SYMBOLS)}


def read_hypotheses(prices, rates, patterns, width):
    by_key = {}
    primary_h = 3 * width
    for horizon in sorted({primary_h, *EXTRA_HORIZONS}):
        entries, exits, returns, paid = alignment(prices, rates, width, horizon)
        split_masks = sample_masks(entries, exits)
        ranges = excursions(prices, entries, exits) if horizon == primary_h else None
        for family in NAMES:
            for index, direction in enumerate((1, -1)):
                signal = np.stack([memory[family][index] for memory in patterns])
                stats = {label: segmented(returns, entries, exits, split_masks[label], paid, signal, direction, width, label, ranges)
                         for label in ("validation", "holdout")}
                by_key[(family, direction, horizon)] = stats
                if horizon == primary_h:
                    # Each strategy is replayed exactly once against base and stress costs.
                    votes = signal.astype(np.int8) * direction
                    yield "primary", {
                        "id": f"{family}-{width}-{'long' if direction == 1 else 'short'}",
                        "family": family, "name": NAMES[family], "timeframe_minutes": width,
                        "direction": "LONG" if direction == 1 else "SHORT", "holding_minutes": horizon,
                        "statistics": stats, **compare(prices, rates, votes, width),
                    }
    for (family, direction, horizon), stats in by_key.items():
        if horizon in EXTRA_HORIZONS:
            # See the primary statistical family when the fixed horizon equals its holding period.
            yield "supplement", {"family": family, "timeframe_minutes": width,
                                 "direction": "LONG" if direction == 1 else "SHORT",
                                 "horizon_minutes": horizon,
                                 "statistics": json.loads(json.dumps(stats))}


def evaluated_models(prices, rates, features, width):
    entries, exits, returns, _ = alignment(prices, rates, width, 3 * width)
    masks = sample_masks(entries, exits)
    week = (entries // (7 * 1440)).astype(np.int32)
    for name, probabilities, stats, size, priors in fit_predict(features, returns, masks, week):
        choices = []
        for cutoff in CUTS:
            votes = votes_for(probabilities, cutoff)
            validation = split_metrics(prices, rates, votes, width, 3 * width, "validation")
            choices.append({"cutoff": cutoff, "validation": validation})
        eligible = [r for r in choices if r["validation"]["trades"] >= 100]
        best = max(eligible, key=lambda row: row["validation"]["net_return"]) if eligible else choices[1]
        print(f"ML {name} {width}m: {size} training events; cutoff {best['cutoff']}", flush=True)
        yield {
            "id": f"ml-{name}-{width}", "family": name, "name": name, "timeframe_minutes": width,
            "holding_minutes": 3 * width, "direction": "LONG/SHORT", "training_examples": size,
            "training_class_priors_down_flat_up": priors, "confidence_grid": choices,
            "selected_cutoff": best["cutoff"], "statistics": stats,
            **compare(prices, rates, votes_for(probabilities, best["cutoff"]), width),
        }


def chronological_segments(rows):
    for row in rows:
        series = pd.Series(row["holdout"]["monthly_returns"])
        row["holdout_segments"] = {
            "2026-01–2026-06": float((1 + series.iloc[:6]).prod() - 1),
            "2026-07–2026-11": float((1 + series.iloc[6:]).prod() - 1),
        }


def rank(rows):
    eligible = [row for row in rows if row["holdout"]["trades"] >= 100]
    order = pd.DataFrame({
        "id": [row["id"] for row in eligible],
        "net": [-row["holdout"]["net_return"] for row in eligible],
        "dd": [row["holdout"]["max_drawdown"] for row in eligible],
        "consistency": [-row["holdout"]["profitable_month_fraction"] for row in eligible],
    }).set_index("id").rank().mean(axis=1)
    ordered = sorted(eligible, key=lambda row: (order[row["id"]], -row["holdout"]["net_return"], row["id"]))
    ranks = {row["id"]: i for i, row in enumerate(ordered, 1)}
    for row in rows:
        row["rank"] = ranks.get(row["id"])
    return sorted(rows, key=lambda row: (row["rank"] is None, row["rank"] or 0, row["id"]))


def benchmarks(prices, rates):
    votes = np.zeros(prices.shape[:2], np.int8)
    for label in ("validation", "holdout"):
        votes[:, OFFSETS[label][0]] = 1
    return {
        "cash": {"net_return": 0., "trades": 0, "max_drawdown": 0.},
        "passive_long_90pct": {label: split_metrics(prices, rates, votes, 1, 0, label, passive=True)
                               for label in ("validation", "holdout")},
    }


def compact_horizons(records):
    for row in records:
        for period, stat in row["statistics"].items():
            # The primary report retains complete per-symbol inference and full simulations.
            row["statistics"][period] = {k: v for k, v in stat.items() if k != "symbols"}
    return records


def write_json(path, payload):
    atomic(path, (json.dumps(payload, indent=2, allow_nan=False, default=lambda obj: obj.item()) + "\n").encode())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=CACHE)
    parser.add_argument("--out", type=Path, default=OUTPUT)
    args = parser.parse_args()
    checksums = fetch_all(args.cache)
    prices, rates, coverage = load(args.cache)
    intervals = segment_market_coverage(prices)
    if any(value < .999 for asset in intervals.values() for value in asset.values()):
        print("G0 coverage below 99.9%; incomplete samples stay excluded and are disclosed", flush=True)
    write_json(args.out / "manifest.json", {"source": "Binance Vision USD-M monthly archives",
               "archive_sha256": checksums, "coverage": coverage, "segment_coverage": intervals,
               "study_commit": os.environ.get("GITHUB_SHA"), "study_run": os.environ.get("GITHUB_RUN_ID"),
               "protocol_sha256": sha256(Path(__file__).with_name("PROTOCOL.md").read_bytes()).hexdigest()})
    patterns, supplement, models, width_bars = [], [], [], {}
    for width in WIDTHS:
        print(f"Starting {width}m", flush=True)
        bars, masks, features = inputs(prices, width)
        # Keep only the actual independent audit window, to bound memory after each timeframe.
        cut = minute("2026-03-16 12:00") - ORIGIN
        width_bars[width] = [bar.iloc[cut // width - 36:cut // width].reset_index(drop=True) for bar in bars]
        for kind, row in read_hypotheses(prices, rates, masks, width):
            (patterns if kind == "primary" else supplement).append(row)
        models.extend(evaluated_models(prices, rates, features, width))
        print(f"Finished {width}m: {len(patterns)} hypotheses, {len(models)} fitted model variants", flush=True)
    for label in ("validation", "holdout"):
        for family in (patterns, supplement, models):
            adjust([row["statistics"][label] for row in family])
    for row in patterns:
        row["confirmed_direction"] = all(
            stat["holm_p"] < .05 and stat["bh_q"] < .05 and (stat["direction_excess"] or 0) > 0
            for stat in row["statistics"].values()
        )
        row["confirmed_net_expectation"] = row["confirmed_direction"] and all(
            (stat["net_expectation_week_bootstrap_95ci"] or [0])[0] > 0
            for stat in row["statistics"].values()
        )
    chronological_segments(patterns + models)
    chart = audit(width_bars, SYMBOLS, args.out / "charts", preselected=True)
    rows = rank(patterns + models)
    write_json(args.out / "report.json", {
        "mode": "historical_futures_only", "pairs": SYMBOLS, "splits": SPLITS,
        "ranked_strategies": rows, "confirmed_directional_hypotheses": sum(r["confirmed_direction"] for r in patterns),
        "confirmed_net_hypotheses": sum(r["confirmed_net_expectation"] for r in patterns),
        "benchmarks": benchmarks(prices, rates), "chart_agent": chart,
    })
    write_json(args.out / "fixed_horizons.json", compact_horizons(supplement))
    print(f"Saved {len(rows)} strategy rows; {len(supplement)} fixed-horizon diagnostics", flush=True)


if __name__ == "__main__":
    main()
