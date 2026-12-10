"""Finite, descriptive state discovery on previously observed USD-M markets."""

import argparse
import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans

from trading_lab.futures.features import bars_for
from trading_lab.g1_cycle.market import CACHE, INVENTORY, ORIGIN, PRIOR, load_market
from trading_lab.g1_cycle.study import INVENTORY_HASH
from .observations import (
    CUTS,
    FEATURES,
    LABELS,
    WINDOWS,
    inputs,
    paths,
    pivot_legs,
    quantiles,
)

DESIGN = Path(__file__).with_name("DESIGN.md")
METRICS = (
    "held_up",
    "held_down",
    "held_either",
    "rejected_either",
    "no_breach",
    "fixed_net_bp",
)


def load_observations():
    if hashlib.sha256(INVENTORY.read_bytes()).hexdigest() != INVENTORY_HASH:
        raise ValueError("The primary news inventory has changed")
    times = np.array(
        sorted(
            {
                int(pd.Timestamp(r["official_release_utc"]).timestamp() // 60) - ORIGIN
                for r in json.loads(INVENTORY.read_text())["fed_pages"]
                if "official_release_utc" in r
            }
        )
    )
    markets = {}
    manifests = {}
    for symbol in ("BTCUSDT", "ETHUSDT"):
        markets[symbol], manifests[symbol] = load_market(symbol, CACHE)
    merged = []
    waves = {}
    profiles = {}
    observations = {}
    for symbol, peer in [("BTCUSDT", "ETHUSDT"), ("ETHUSDT", "BTCUSDT")]:
        m = markets[symbol]
        f, b = inputs(m, bars_for(markets[peer].data, 5), times)
        waves[symbol] = pivot_legs(b, f)
        decisions = f.decision.to_numpy()
        windows = np.searchsorted(CUTS[1:], decisions, side="right")
        end = np.array(CUTS[1:])[np.minimum(windows, 2)]
        grid = np.flatnonzero(
            (decisions % 30 == 0)
            & (decisions + 32 < end)
            & np.isfinite(f[list(FEATURES)].to_numpy()).all(axis=1)
            & f.warm
        )
        t = decisions[grid]
        good = m.missing[t + 33] == m.missing[t]
        grid = grid[good]
        table = f.iloc[grid].copy().reset_index(drop=True)
        table["symbol"] = symbol
        table["window"] = windows[grid]
        table["side"] = np.sign(table.impulse30).astype(int)
        for s, tag in [(1, "long"), (-1, "short")]:
            side = np.full(len(grid), s)
            base = paths(m, f, grid, side, 1)
            stress = paths(m, f, grid, side, 2)
            table["label"] = base["label"]
            table["raw"] = base["raw"]
            for k in (
                "fixed",
                "dynamic",
                "trailing",
                "mfe",
                "mae",
                "gross_capture",
                "target_first",
                "stop_first",
                "funding",
                "friction",
            ):
                table[f"{tag}_{k}"] = base[k]
            for k in ("fixed", "dynamic", "trailing"):
                table[f"{tag}_stress_{k}"] = stress[k]
        profiles[symbol] = {}
        observations[symbol] = {}
        for wi, w in enumerate(WINDOWS):
            seg = table[table.window == wi]
            observations[symbol][w] = len(seg)
            sub = {}
            for idx, name in enumerate(LABELS):
                group = seg[seg.label == idx]
                sub[name] = {
                    "n": len(group),
                    "frequency": len(group) / len(seg),
                    "feature_q05_50_95": {k: quantiles(group[k]) for k in FEATURES},
                }
            profiles[symbol][w] = sub
        merged.append(table)
    return (
        pd.concat(merged, ignore_index=True),
        waves,
        profiles,
        dict(sources=manifests, eligible_by_asset_window=observations),
    )


def discover(df):
    columns = list(FEATURES)
    x = df[columns].to_numpy()
    groups = [
        np.flatnonzero(((df.symbol == s) & (df.window == 0)).to_numpy())
        for s in ("BTCUSDT", "ETHUSDT")
    ]
    rng = np.random.default_rng(74619)
    size = min(map(len, groups))
    ix = np.concatenate([rng.choice(g, size, replace=False) for g in groups])
    mu = x[ix].mean(axis=0)
    sd = x[ix].std(axis=0)
    if not (sd > 0).all():
        raise ValueError("Degenerate discovery feature")
    z = np.clip((x - mu) / sd, -5, 5)
    model = KMeans(n_clusters=6, n_init=5, random_state=74619).fit(z[ix])
    order = np.argsort(model.cluster_centers_[:, 0])
    df["state"] = np.argsort(order)[model.predict(z)]
    prev = df.state.shift(1)
    ok = (
        (df.symbol == df.symbol.shift())
        & (df.window == df.window.shift())
        & (df.decision.diff() == 30)
    )
    df["previous"] = prev.where(ok, -1).astype(int)
    return dict(
        feature_order=columns,
        fit_rows_per_market=size,
        mean=mu.tolist(),
        std=sd.tolist(),
        clip_standard_deviations=5,
        centroids_z=model.cluster_centers_[order].tolist(),
        descriptive_state_profiles=[
            dict(
                state=i,
                n=int((df.state == i).sum()),
                raw_feature_medians=df[df.state == i][columns].median().to_dict(),
            )
            for i in range(6)
        ],
    )


def match_cohort(df, member):
    slots = df.decision.to_numpy()
    reg = df.high_vol.to_numpy()
    w = df.window.to_numpy()
    g = df.symbol.to_numpy()
    used = np.zeros(len(df), bool)
    by_time = {(s, t): i for i, (s, t) in enumerate(zip(g, slots))}
    a = []
    b = []
    for i in np.flatnonzero(member):
        for lag in range(1, 29):
            j = by_time.get((g[i], slots[i] - 1440 * lag))
            if (
                j is not None
                and not member[j]
                and not used[j]
                and reg[i] == reg[j]
                and w[i] == w[j]
            ):
                used[j] = True
                a.append(i)
                b.append(j)
                break
    return np.array(a, int), np.array(b, int)


def selected(df, idx, side, name):
    return np.where(
        side == 1,
        df["long_" + name].to_numpy()[idx],
        np.where(side == -1, df["short_" + name].to_numpy()[idx], 0.0),
    )


def avg(a):
    return float(np.mean(a)) if len(a) else None


def block_intervals(x, weeks):
    if len(x) == 0 or len(np.unique(weeks)) < 2:
        return [None] * len(METRICS)
    weeks = weeks - weeks.min()
    n = int(weeks.max()) + 1
    length = min(n, 4)
    rng = np.random.default_rng(74619)
    nblocks = (n + length - 1) // length
    starts = rng.integers(0, n, (999, nblocks))
    indices = ((starts[:, :, None] + np.arange(length)) % n).reshape(999, -1)[:, :n]
    c = np.bincount(weeks, minlength=n)[indices].sum(axis=1)
    out = []
    for col in x.T:
        s = np.bincount(weeks, weights=col, minlength=n)[indices].sum(axis=1)
        out.append(np.quantile(s[c > 0] / c[c > 0], [0.025, 0.975]).tolist())
    return out


def metrics(df, i, side):
    y = df.label.to_numpy()[i]
    return np.column_stack(
        (
            y == 0,
            y == 2,
            np.isin(y, [0, 2]),
            np.isin(y, [1, 3]),
            y == 4,
            selected(df, i, side, "fixed"),
        )
    )


def counts(df, i):
    return dict(
        zip(
            LABELS,
            np.bincount(df.label.to_numpy()[i], minlength=6).tolist(),
            strict=True,
        )
    )


def cohort(df, member, definition):
    a, b = match_cohort(df, member)
    all_ = np.flatnonzero(member)
    s = df.side.to_numpy()[a]
    all_side = df.side.to_numpy()[all_]
    x, y = metrics(df, a, s), metrics(df, b, s)
    delta = x - y
    dec = df.decision.to_numpy()
    weeks = (dec[a] + ORIGIN + 3 * 1440) // 10080
    intervals = block_intervals(delta, weeks)
    records = {
        k: dict(
            event=avg(x[:, j]),
            control=avg(y[:, j]),
            difference=avg(delta[:, j]),
            ci95=intervals[j],
        )
        for j, k in enumerate(METRICS)
    }
    stability = {}
    for col, groups in [
        ("symbol", ["BTCUSDT", "ETHUSDT"]),
        ("window", [0, 1, 2]),
        ("high_vol", [False, True]),
    ]:
        vals = df[col].to_numpy()
        stability[col] = {}
        for group in groups:
            mask = vals[a] == group
            key = WINDOWS[group] if col == "window" else str(group)
            stability[col][key] = {
                "n": int(mask.sum()),
                "available": int((vals[all_] == group).sum()),
                "eligible_observations": int((vals == group).sum()),
                "difference": dict(
                    zip(METRICS, [avg(z[mask]) for z in delta.T], strict=True)
                ),
            }
    execution = {}
    for k in (
        "fixed",
        "dynamic",
        "trailing",
        "stress_fixed",
        "stress_dynamic",
        "stress_trailing",
        "mfe",
        "mae",
        "target_first",
        "stop_first",
        "funding",
        "friction",
    ):
        execution[k] = dict(
            event=avg(selected(df, a, s, k)), control=avg(selected(df, b, s, k))
        )
    mfe = selected(df, a, s, "mfe").sum()
    captured = selected(df, a, s, "gross_capture").sum()
    lab = df.label.to_numpy()[all_]
    rev = ((all_side > 0) & (lab == 2)) | ((all_side < 0) & (lab == 0))
    return dict(
        definition=definition,
        observed=len(all_),
        share=len(all_) / len(df),
        matched=len(a),
        unmatched=len(all_) - len(a),
        occupied_weeks=len(np.unique(weeks)),
        all_outcome_counts=counts(df, all_),
        matched_control_counts=counts(df, b),
        matched_event_counts=counts(df, a),
        prior_direction_reversal_rate=avg(rev),
        median_previous_features={
            k: avg([]) if not len(all_) else float(np.median(df[k].to_numpy()[all_]))
            for k in FEATURES
        },
        effects=records,
        stability=stability,
        execution_bp_or_frequency=execution,
        capture_ratio=float(captured / mfe) if mfe else None,
        hold_bp=0,
        distinct_release_times=len(np.unique(dec[all_]))
        if definition.startswith("FOMC")
        else None,
    )


def run(folder):
    df, waves, profiles, manifest = load_observations()
    model = discover(df)
    masks = {}
    for i in range(6):
        masks[f"state_{i}"] = (df.state == i, f"Current state {i}")
    for i in range(6):
        for j in range(6):
            masks[f"transition_{i}_{j}"] = (
                (df.previous == i) & (df.state == j),
                f"Previous state {i}, current state {j} on consecutive UTC half-hours",
            )
    for k in ("outside_up", "outside_down", "failed_up", "failed_down"):
        masks[k] = (df[k], k + " versus preceding 12 completed five-minute bars")
    masks["fomc"] = (df.news, "FOMC official release 5–30 minutes earlier")
    catalog = {
        name: cohort(df, mask.to_numpy(), definition)
        for name, (mask, definition) in masks.items()
    }
    folder.mkdir(parents=True, exist_ok=True)
    manifest.update(
        code=os.environ.get("GITHUB_SHA"),
        ci=os.environ.get("GITHUB_RUN_ID"),
        design_sha256=hashlib.sha256(DESIGN.read_bytes()).hexdigest(),
        news_sha256=INVENTORY_HASH,
        g0_sha256=hashlib.sha256(PRIOR.read_bytes()).hexdigest(),
        eligible=len(df),
    )
    for name, obj in [
        ("manifest", manifest),
        ("states", model),
        ("catalog", catalog),
        ("waves", waves),
        ("outcome_profiles", profiles),
    ]:
        (folder / f"{name}.json").write_text(
            json.dumps(obj, indent=2, allow_nan=False) + "\n"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    run(parser.parse_args().out)
