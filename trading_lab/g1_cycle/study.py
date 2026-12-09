"""One preregistered G1 study. No portfolio, order endpoint or model selection."""

import argparse
import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm, t as student

from trading_lab.futures.archive import minute
from trading_lab.futures.statistics import adjust
from .market import (
    CACHE,
    INVENTORY,
    ORIGIN,
    PRIOR,
    bar_inputs,
    event_signals,
    load_market,
    outcome,
    signals,
)

WINDOWS = {
    "development": ("2023-01-01", "2025-01-01"),
    "replication_2025": ("2025-01-01", "2026-01-01"),
    "stability_2026": ("2026-01-01", "2026-12-01"),
}
HORIZONS = (5, 15, 30, 60, 240)
WEEK = 7 * 1440
INVENTORY_HASH = "873cd9cee55b653e71ebed478e14fdf899c1bea283b2723951fcdcef83e0df17"
PROTOCOL = Path(__file__).with_name("PROTOCOL.md")


def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def avg(a):
    return float(np.mean(a)) if len(a) else None


def distribution(a):
    return np.quantile(a, [0.05, 0.50, 0.95]).tolist() if len(a) else None


def inference(a, weeks, bins):
    n = len(a)
    counts = np.bincount(weeks, minlength=bins)
    sums = np.bincount(weeks, weights=a, minlength=bins)
    k = int((counts > 0).sum())
    out = dict(
        mean_bp=avg(a),
        weekly_blocks=k,
        effective_week_count=n * n / float(counts @ counts) if n else 0.0,
        ci95_bp=None,
        cluster_se_bp=None,
        mde80_bp=None,
        p=1.0,
    )
    if k < 2:
        return out
    mu = a.mean()
    err = np.sqrt(k / (k - 1) * np.sum((sums - mu * counts) ** 2)) / n
    sample = np.random.default_rng(74619).integers(bins, size=(4999, bins))
    count = counts[sample].sum(axis=1)
    boot = sums[sample].sum(axis=1)[count > 0] / count[count > 0]
    out.update(
        ci95_bp=np.quantile(boot, [0.025, 0.975]).tolist(),
        cluster_se_bp=float(err),
        mde80_bp=float((student.ppf(0.95, k - 1) + norm.ppf(0.80)) * err),
        p=float(student.sf(mu / err, k - 1)) if err > 0 else 1.0,
    )
    return out


def valid(market, decision, horizon, start, end):
    # Compare identical eligible events under both latencies, including every intervening minute.
    result = (decision - WEEK >= start) & (decision + 2 + horizon < end)
    rows = np.flatnonzero(result)
    for delay in (-WEEK, 0):
        begin = decision[rows] + delay + 1
        result[rows] &= market.missing[begin + horizon + 2] == market.missing[begin]
    return result


def summarize(
    market, decision, sides, kind, event_id, after_event, horizon, window, high, low
):
    start, end = [minute(t) - ORIGIN for t in WINDOWS[window]]
    original = valid(market, decision, horizon, start, end) & (sides != 0)
    filter_ = kind == "fomc_filter"
    chosen = original & after_event if filter_ else original
    t, side = decision[chosen], sides[chosen]
    entry = t + 1
    baseline = outcome(market, entry - WEEK, horizon, side)
    base, stress = (
        outcome(market, entry, horizon, side),
        outcome(market, entry + 1, horizon, side, 2),
    )
    net = -base.net if filter_ else base.net
    lift = net if filter_ else net - baseline.net
    stress_gain = -stress.net if filter_ else stress.net
    # 1970-01-01 was Thursday. Weeks start Monday, including partial end weeks.
    first_week = (ORIGIN + start + 3 * 1440) // WEEK
    weeks = (ORIGIN + t + 3 * 1440) // WEEK - first_week
    bins = (ORIGIN + end - 1 + 3 * 1440) // WEEK - first_week + 1
    net_test, lift_test = inference(net, weeks, bins), inference(lift, weeks, bins)
    releases = len(np.unique(event_id[chosen])) if kind.startswith("fomc") else None
    n = len(t)
    support = (n if releases is None else releases) >= 200 and net_test[
        "weekly_blocks"
    ] >= 30
    mfe_long = (high[entry + horizon - 1] / market.data[entry, 0] - 1) * 10_000
    mae_long = (low[entry + horizon - 1] / market.data[entry, 0] - 1) * 10_000
    months = (
        pd.to_datetime((ORIGIN + t) * 60, unit="s", utc=True)
        .strftime("%Y-%m")
        .to_numpy()
    )
    monthly = {}
    for month in pd.date_range(*WINDOWS[window], inclusive="left", freq="MS").strftime(
        "%Y-%m"
    ):
        mask = months == month
        monthly[month] = dict(
            events=int(mask.sum()),
            net_bp=avg(net[mask]),
            lift_bp=avg(lift[mask]),
            stress_bp=avg(stress_gain[mask]),
        )
    row = dict(
        events=n,
        original_decisions=int(original.sum()),
        independent_releases=releases,
        events_per_calendar_day=n / ((end - start) / 1440),
        adequate_support=bool(support),
        p=max(net_test["p"], lift_test["p"]) if support else 1.0,
        net=net_test,
        incremental=lift_test,
        stress_net_bp=avg(stress_gain),
        net_q05_50_95_bp=distribution(net),
        positive_months=sum(
            m["net_bp"] is not None and m["net_bp"] > 0 for m in monthly.values()
        ),
        months=monthly,
        direction={
            name: dict(events=int((side == s).sum()), net_bp=avg(net[side == s]))
            for s, name in ((1, "long"), (-1, "short"))
        },
        underlying_trade=dict(
            gross_bp=avg(base.gross),
            net_bp=avg(base.net),
            breakeven_roundtrip_cost_bp=avg(base.gross - base.funding_cost),
            commission_bp=avg(base.fee),
            half_spreads_paid_bp=avg(base.spread),
            slippage_bp=avg(base.slip),
            funding_cost_bp=avg(base.funding_cost),
            matched_net_bp=avg(baseline.net),
            matched_gross_bp=avg(baseline.gross),
            up=avg(base.raw > 0),
            down=avg(base.raw < 0),
            flat=avg(base.raw == 0),
            matched_up=avg(baseline.raw > 0),
            matched_down=avg(baseline.raw < 0),
            mean_abs_move_bp=avg(np.abs(base.raw)),
            matched_abs_move_bp=avg(np.abs(baseline.raw)),
            mfe_bp=avg(np.where(side > 0, mfe_long, -mae_long)),
            mae_bp=avg(np.where(side > 0, mae_long, -mfe_long)),
        ),
    )
    if filter_:
        current = outcome(market, decision[original] + 1, horizon, sides[original]).net
        row["filter_comparison"] = dict(
            baseline_bp_per_original=avg(current),
            with_filter_bp_per_original=float(
                (current.sum() + net.sum()) / len(current)
            )
            if len(current)
            else None,
            lift_bp_per_original=float(net.sum() / len(current))
            if len(current)
            else None,
            lift_bp_per_skipped=avg(net),
            skipped=n,
            retained=int(original.sum()) - n,
        )
    return row


def passes(row):
    return (
        row["adequate_support"]
        and row["by_q"] <= 0.05
        and row["net"]["ci95_bp"][0] > 0
        and row["incremental"]["ci95_bp"][0] > 0
        and row["stress_net_bp"] > 0
    )


def analyze_market(symbol, market, leader, releases, selected=None):
    features = bar_inputs(market)
    sides = signals(leader, features)
    if symbol == "BTCUSDT":
        sides.pop("btc_lead")
    decision = (np.arange(len(features)) + 1) * 5
    reaction, after, ids = event_signals(market, decision, releases)
    sides["fomc_reaction"] = reaction
    assert not np.any((sides["absorption"] != 0) & (sides["persistent_flow"] != 0))
    sides["fomc_filter"] = sides["absorption"] + sides["persistent_flow"]
    rows = []
    for h in HORIZONS:
        groups = [name for name in sides if selected is None or (name, h) in selected]
        if not groups:
            continue
        hi = pd.Series(market.data[:, 1]).rolling(h).max().to_numpy()
        lo = pd.Series(market.data[:, 2]).rolling(h).min().to_numpy()
        for name in groups:
            rows.append(
                dict(
                    symbol=symbol,
                    mechanism=name,
                    horizon_min=h,
                    windows={
                        w: summarize(
                            market,
                            decision,
                            sides[name],
                            name,
                            ids,
                            after,
                            h,
                            w,
                            hi,
                            lo,
                        )
                        for w in WINDOWS
                    },
                )
            )
    return rows


def decide(rows):
    for w in WINDOWS:
        adjust([r["windows"][w] for r in rows])
    for row in rows:
        checks = [row["windows"][w] for w in ("replication_2025", "stability_2026")]
        if all(map(passes, checks)):
            row["status"] = "PASS"
        elif all(c["adequate_support"] for c in checks):
            row["status"] = "FAIL"
        else:
            row["status"] = "INCONCLUSIVE"


def run(cache, out):
    inventory = json.loads(INVENTORY.read_text())
    release = np.array(
        sorted(
            {
                int(pd.Timestamp(r["official_release_utc"]).timestamp() // 60) - ORIGIN
                for r in inventory["fed_pages"]
                if "official_release_utc" in r
            }
        ),
        dtype=np.int64,
    )
    if digest(INVENTORY) != INVENTORY_HASH or len(release) != 31:
        raise ValueError("Unrecognized frozen release inventory")
    rows, sources = [], {}
    for symbol in ("BTCUSDT", "ETHUSDT"):
        market, sources[symbol] = load_market(symbol, cache)
        if symbol == "BTCUSDT":
            leader = bar_inputs(market)
        rows += analyze_market(symbol, market, leader, release)
    if len(rows) != 45:
        raise AssertionError("Incomplete primary family")
    decide(rows)
    candidates = {
        (r["mechanism"], r["horizon_min"]) for r in rows if r["status"] == "PASS"
    }
    follow = []
    if candidates:
        market, sources["SOLUSDT"] = load_market("SOLUSDT", cache)
        follow = analyze_market("SOLUSDT", market, leader, release, candidates)
        decide(follow)
    out.mkdir(parents=True, exist_ok=True)
    manifest = dict(
        commit=os.getenv("GITHUB_SHA"),
        ci_run=os.getenv("GITHUB_RUN_ID"),
        protocol_sha256=digest(PROTOCOL),
        release_inventory_sha256=digest(INVENTORY),
        g0_manifest_sha256=digest(PRIOR),
        markets=sources,
    )
    for filename, obj in [
        ("manifest.json", manifest),
        (
            "report.json",
            dict(
                units="bp per opening notional per conditional opportunity, no portfolio",
                primary=rows,
                sol=follow,
            ),
        ),
    ]:
        (out / filename).write_text(json.dumps(obj, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=CACHE)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.cache, args.out)
