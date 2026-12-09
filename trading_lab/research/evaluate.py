"""Repeat the committed walk-forward protocol and export complete results."""

import argparse
import json
from hashlib import sha256
from itertools import pairwise
from math import fsum, prod
from pathlib import Path

import numpy as np
import pandas as pd

from trading_lab.data import REVISION, atomic_write, load_candles
from trading_lab.replay import replay
from trading_lab.research.inputs import BOUNDARIES, DEFAULT_CACHE, START, WARMUP, briefs
from trading_lab.research.strategies import COMPARATOR, FAMILIES, build_signals
from trading_lab.settings import INITIAL

BASE_COST = {"fee": 0.001, "slippage": 0.0005}
STRESS_COST = {"fee": 0.002, "slippage": 0.0015}
MIN_TRADES = 12
FIXED = {
    "ema_fixed": ("Fixed EMA comparator", "EMA 24/120 long regime", (COMPARATOR,)),
    "ai": (
        "TradingAgents + fixed EMA",
        "Monthly multi-agent entry gate on identical EMA",
        (COMPARATOR,),
    ),
}


def ordered_journal(path, inputs):
    journal = [
        json.loads(line) for line in path.read_text().splitlines() if line.strip()
    ]
    if len(journal) != len(inputs):
        raise ValueError(
            f"Expected {len(inputs)} model checkpoints, found {len(journal)}"
        )
    for record, expected in zip(journal, inputs, strict=True):
        if (
            record["as_of"] != expected["as_of"]
            or record["features"] != expected["markets"]
        ):
            raise ValueError(
                "Agent journal does not match the chronological model inputs"
            )
        if record["decision"] not in {"ALLOW", "BLOCK"}:
            raise ValueError("Invalid gate decision")
        roles = [agent["role"] for agent in record["agents"]]
        if roles != ["quant", "risk", "allocator"]:
            raise ValueError("Journal missing TradingAgents roles")
    if (
        len({(row["model"], row["model_sha256"], row["protocol"]) for row in journal})
        != 1
    ):
        raise ValueError("Inconsistent models or protocols in the journal")
    return journal


def summarize(result):
    trades = result["trades"]
    profits = fsum(trade["pnl"] for trade in trades if trade["pnl"] > 0)
    losses = -fsum(trade["pnl"] for trade in trades if trade["pnl"] < 0)
    return {
        "final_equity": result["final_equity"],
        "net_return": result["final_equity"] / INITIAL - 1,
        "max_drawdown": result["max_drawdown"],
        "worst_day": result["worst_day"],
        "trades": len(trades),
        "fees": result["total_fees"],
        "profit_factor": profits / losses if losses else None,
        "disabled": result["strategy_disabled"],
        "risk_events": result["risk_events"],
    }


def daily_returns(result):
    points = result["equity_curve"][23::24]
    equity = [INITIAL, *(point["equity"] for point in points)]
    return [current / previous - 1 for previous, current in pairwise(equity)]


def price_strategy(frames, family, choices, folds, decisions):
    signal_grid = {params: build_signals(family, frames, params) for params in choices}

    def run(params, start, end, *, gate=False, costs=BASE_COST):
        return replay(
            frames,
            start,
            end,
            signals_by_pair=signal_grid[params],
            entries_allowed=decisions,
            disable_underperformance=gate,
            **costs,
        )

    outputs = []
    for start, end in folds:
        training = []
        for params in choices:
            fit = summarize(run(params, START, start))
            score = fit["net_return"] / max(fit["max_drawdown"], 0.01)
            training.append({"parameters": params, "score": score, **fit})
        eligible = [i for i, fit in enumerate(training) if fit["trades"] >= MIN_TRADES]
        chosen = (
            max(eligible, key=lambda i: training[i]["score"])
            if eligible
            else len(choices) // 2
        )
        params = choices[chosen]
        gated = run(params, start, end, gate=True)
        outputs.append(
            {
                "train_end": start.date().isoformat(),
                "control_end_exclusive": end.date().isoformat(),
                "chosen_preset": chosen,
                "grid": training,
                "control": summarize(gated),
                "without_disable": summarize(run(params, start, end)),
                "stress": summarize(
                    run(params, start, end, gate=True, costs=STRESS_COST)
                ),
                "daily_returns": daily_returns(gated),
            }
        )
    return outputs


def aggregate(folds, field):
    return prod(1 + fold[field]["net_return"] for fold in folds) - 1


def annualize(net, days):
    return (1 + net) ** (365 / days) - 1


def rank(rows):
    eligible = [row for row in rows if row["control_trades"] >= MIN_TRADES]
    for i, row in enumerate(
        sorted(eligible, key=lambda row: row["control_return"], reverse=True), 1
    ):
        row["rank"] = i
    return sorted(rows, key=lambda row: (row["rank"] or np.inf, -row["control_return"]))


def paired_interval(ai_folds, comparator_folds):
    """Descriptive uncertainty from paired circular seven-day resampling within each fold."""
    rng = np.random.default_rng(20261209)
    log_gap = np.zeros(2_000)
    for ai, algo in zip(ai_folds, comparator_folds, strict=True):
        delta = np.log1p(ai["daily_returns"]) - np.log1p(algo["daily_returns"])
        blocks = rng.integers(len(delta), size=(len(log_gap), (len(delta) + 6) // 7))
        indices = ((blocks[:, :, None] + np.arange(7)) % len(delta)).reshape(
            len(log_gap), -1
        )
        log_gap += delta[indices[:, : len(delta)]].sum(axis=1)
    return np.expm1(np.quantile(log_gap, [0.025, 0.975])).tolist()


def evaluate(frames, journal):
    folds = tuple(pairwise(BOUNDARIES))
    months = {row["as_of"][:7]: row["decision"] for row in journal}

    def ai_gate(stamp):
        return months.get(stamp.strftime("%Y-%m")) == "ALLOW"

    rows = []
    for family, (name, mechanism, choices) in (FAMILIES | FIXED).items():
        controls = price_strategy(
            frames, family, choices, folds, ai_gate if family == "ai" else None
        )
        first = controls[0]["grid"][controls[0]["chosen_preset"]]
        control_return = aggregate(controls, "control")
        rows.append(
            {
                "id": family,
                "name": name,
                "mechanism": mechanism,
                "rank": None,
                "train_return_2025": first["net_return"],
                "control_return": control_return,
                "without_disable_return": aggregate(controls, "without_disable"),
                "stress_return": aggregate(controls, "stress"),
                "final_control_return": controls[-1]["control"]["net_return"],
                "control_trades": sum(fold["control"]["trades"] for fold in controls),
                "control_fees": fsum(fold["control"]["fees"] for fold in controls),
                "control_max_drawdown": max(
                    fold["control"]["max_drawdown"] for fold in controls
                ),
                "disabled_folds": sum(
                    fold["control"]["disabled"] is not None for fold in controls
                ),
                "preset_changes": sum(
                    a["chosen_preset"] != b["chosen_preset"]
                    for a, b in pairwise(controls)
                ),
                "annualized_train_control_gap": first["net_return"]
                - annualize(control_return, (BOUNDARIES[-1] - BOUNDARIES[0]).days),
                "folds": controls,
            }
        )
        print(
            f"{family}: train {first['net_return']:+.2%}, walk-forward {control_return:+.2%}",
            flush=True,
        )

    tuned = pd.DataFrame([row for row in rows if row["id"] in FAMILIES])
    rank_association = (
        tuned["train_return_2025"].rank().corr(tuned["control_return"].rank())
    )
    fold_ranks = pd.DataFrame(
        {
            row["id"]: [fold["control"]["net_return"] for fold in row["folds"]]
            for row in rows
            if row["id"] in FAMILIES
        }
    ).rank(axis=1, ascending=False)
    stability = [
        float(fold_ranks.iloc[i].corr(fold_ranks.iloc[i + 1]))
        for i in range(len(fold_ranks) - 1)
    ]
    by_id = {row["id"]: row for row in rows}
    return {
        "strategies": rank(rows),
        "diagnostics": {
            "train_control_rank_correlation": None
            if pd.isna(rank_association)
            else float(rank_association),
            "adjacent_control_rank_correlations": [
                None if pd.isna(x) else x for x in stability
            ],
            "tuned_positive_control": int((tuned["control_return"] > 0).sum()),
            "tuned_positive_stress": int((tuned["stress_return"] > 0).sum()),
            "ai_relative_control_return": (1 + by_id["ai"]["control_return"])
            / (1 + by_id["ema_fixed"]["control_return"])
            - 1,
            "ai_relative_return_block_bootstrap_95pct": paired_interval(
                by_id["ai"]["folds"], by_id["ema_fixed"]["folds"]
            ),
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--journal", type=Path, default=Path("trading_lab/runs/agent-journal.jsonl")
    )
    parser.add_argument(
        "--out", type=Path, default=Path("trading_lab/results/stage2.json")
    )
    args = parser.parse_args()
    frames, sources = load_candles(
        DEFAULT_CACHE, START, BOUNDARIES[-1], warmup_hours=WARMUP
    )
    journal = ordered_journal(args.journal, briefs(frames))
    result = evaluate(frames, journal)
    model = journal[0]
    result.update(
        {
            "protocol": "stage2-monthly-v1",
            "source": {"revision": REVISION, "sha256": sources},
            "training_start": START.date().isoformat(),
            "control_boundaries": [day.date().isoformat() for day in BOUNDARIES],
            "pairs": list(frames),
            "initial_equity": INITIAL,
            "costs_per_side": {"base": BASE_COST, "stress": STRESS_COST},
            "disable_rule": {"lookback_trades": 12, "loss_threshold": 0.02},
            "agent_model": {
                "name": model["model"],
                "sha256": model["model_sha256"],
                "journal_sha256": sha256(args.journal.read_bytes()).hexdigest(),
                "checkpoints": len(journal),
                "allows": sum(row["decision"] == "ALLOW" for row in journal),
                "invalid_checkpoints": sum(
                    row["reason"] == "invalid_agent_output" for row in journal
                ),
            },
        }
    )
    atomic_write(
        args.out,
        (
            json.dumps(
                result, indent=2, allow_nan=False, default=lambda obj: obj.item()
            )
            + "\n"
        ).encode(),
    )
    print(f"Saved {args.out}")


if __name__ == "__main__":
    main()
