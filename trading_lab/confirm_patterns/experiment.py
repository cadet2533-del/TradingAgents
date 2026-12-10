"""One-shot, offline statistical experiment on the sealed, disjoint 2027–28 window."""

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from trading_lab.discovery.observations import FEATURES, inputs
from trading_lab.futures.archive import (
    CACHE,
    fetch_archive,
    minute,
    paths,
    read_archive,
)
from trading_lab.futures.features import bars_for
from trading_lab.futures.statistics import adjust
from trading_lab.g1_cycle.market import Market, outcome

START, END = "2027-07-01", "2028-07-01"
MODEL = Path("trading_lab/results/discovery/states.json")
MODEL_HASH = "88f4170d44b115b5a551ac60bd466e676c29e7cbc11dbb4d1a9f213d2828db1f"


def sealed(now):
    if now < datetime(2028, 7, 1, tzinfo=timezone.utc):
        raise ValueError("NOT RUN: independent window closes 2028-07-01 UTC")


def market_data(symbol):
    origin = minute(START)
    length = minute(END) - origin
    data = np.full((length, 7), np.nan)
    times = []
    rates = []
    manifest = {}
    for month in pd.date_range(START, END, freq="MS", inclusive="left"):
        k, f = paths(symbol, month)
        left = minute(month) - origin
        right = minute(month + pd.offsets.MonthBegin()) - origin
        for path in (k, f):
            manifest[path] = fetch_archive(CACHE, path)
        raw = read_archive(CACHE / k, [0, 1, 2, 3, 4, 5, 8, 9])
        t = raw[:, 0] / 60000 - origin
        o, h, low, c, v, tr, taker = raw[:, 1:].T
        if (
            len(t) / (right - left) < 0.999
            or not np.isfinite(raw[:, :6]).all()
            or np.any(t % 1)
            or np.any(np.diff(t) <= 0)
            or not (left <= t[0] <= t[-1] < right)
            or np.any(low <= 0)
            or np.any(low > np.minimum(o, c))
            or np.any(h < np.maximum(o, c))
            or np.any(v < 0)
        ):
            raise ValueError("BLOCKED: invalid OHLCV or coverage " + k)
        bad = (
            ~np.isfinite(tr + taker)
            | (tr < 0)
            | (tr % 1 != 0)
            | (taker < 0)
            | (taker > v + 1e-8)
        )
        raw[bad, 6:] = np.nan
        data[t.astype(int)] = raw[:, 1:]
        fr = read_archive(CACHE / f, [0, 1, 2])
        stamp = fr[:, 0] - origin * 60000
        if (
            not len(fr)
            or not np.isfinite(fr).all()
            or np.any((fr[:, 1] <= 0) | (fr[:, 1] > 24) | (abs(fr[:, 2]) >= 1))
            or np.any((stamp < left * 60000) | (stamp >= right * 60000))
            or np.any(stamp % 1)
        ):
            raise ValueError("BLOCKED: invalid funding " + f)
        times.extend(stamp.astype(np.int64))
        rates.extend(fr[:, 2])
    if np.max(np.diff([0, *times, length * 60000])) > 24 * 3600000:
        raise ValueError("BLOCKED: funding coverage")
    return Market.from_arrays(data, np.array(times), np.array(rates)), manifest


def labels(m, entry, threshold):
    p = m.data[:, 0]
    base = p[entry]
    upper = base + threshold
    lower = base - threshold
    which = np.zeros(len(entry), int)
    for j in range(30):
        o, h, lo = m.data[entry + j, :3].T
        up = h >= upper
        dn = lo <= lower
        free = which == 0
        which[free & up & (~dn | (o >= upper))] = 1
        which[free & dn & (~up | (o <= lower))] = -1
        which[free & up & dn & (o < upper) & (o > lower)] = 2
    exit_ = p[entry + 30]
    held = ((which == 1) & (exit_ >= base + threshold / 2)) | (
        (which == -1) & (exit_ <= base - threshold / 2)
    )
    return held, which == 0


def make_table(symbol, m, peer, model):
    f, _ = inputs(m, bars_for(peer.data, 5), np.array([], int))
    f = f[f.decision % 30 == 0].copy()
    count = 28 * 48
    rank = f.atr_bp.rolling(count).rank(pct=True)
    f["decile"] = np.minimum(9, np.ceil(10 * rank) - 1)
    features = f[list(FEATURES)].to_numpy()
    complete = np.isfinite(features).all(axis=1)
    z = np.clip((features - np.array(model["mean"])) / model["std"], -5, 5)
    centers = np.array(model["centroids_z"])
    f["state"] = np.where(
        complete, np.argmin(((z[:, None, :] - centers) ** 2).sum(axis=2), axis=1), -1
    )
    f["prev"] = f.state.shift()
    f = f[
        (f.state >= 0)
        & (f.prev >= 0)
        & f.decile.notna()
        & (f.decision + 32 < len(m.data))
    ]
    t = f.decision.to_numpy()
    f = f[m.missing[t + 33] == m.missing[t]].copy()
    t = f.decision.to_numpy()
    p = m.data[t + 1, 0]
    f["symbol"] = symbol
    for tag, thr in [("atr", 2 * f.atr.to_numpy()), ("fixed", 0.004 * p)]:
        f["held_" + tag], f["quiet_" + tag] = labels(m, t + 1, thr)
    side = np.sign(f.impulse30.to_numpy())
    f["net"] = np.where(side != 0, outcome(m, t + 1, 30, side).net, 0)
    f["stress"] = np.where(side != 0, outcome(m, t + 2, 30, side, 2).net, 0)
    return f.reset_index(drop=True)


def pairs(df, member, control):
    rng = np.random.default_rng(74619)
    used = set()
    lookup = {k: i for i, k in enumerate(zip(df.symbol, df.decision, df.decile))}
    a = []
    b = []
    for i in np.flatnonzero(member):
        row = df.iloc[i]
        options = []
        for lag in range(1, 29):
            j = lookup.get((row.symbol, row.decision - 1440 * lag, row.decile))
            if j is not None and j not in used and control[j]:
                options.append(j)
        if options:
            j = int(rng.choice(options))
            a.append(i)
            b.append(j)
            used.add(j)
    return np.array(a, int), np.array(b, int)


def uncertainty(x, weeks):
    if not len(x):
        return dict(mean=None, ci95=None, p=1.0)
    mu = float(np.mean(x))
    t = weeks - weeks.min()
    n = int(t.max()) + 1
    if len(np.unique(t)) < 2:
        return dict(mean=mu, ci95=None, p=1.0)
    length = min(4, n)
    starts = np.random.default_rng(74619).integers(
        n, size=(4999, (n + length - 1) // length)
    )
    idx = ((starts[:, :, None] + np.arange(length)) % n).reshape(4999, -1)[:, :n]
    counts = np.bincount(t, minlength=n)[idx].sum(axis=1)
    sums = np.bincount(t, weights=x, minlength=n)[idx].sum(axis=1)
    boot = sums[counts > 0] / counts[counts > 0]
    return dict(
        mean=mu,
        ci95=np.quantile(boot, [0.025, 0.975]).tolist(),
        p=float((1 + np.sum(boot - mu >= mu)) / (len(boot) + 1)),
    )


def evaluate(df):
    rows = []
    state = df.state.to_numpy()
    prev = df.prev.to_numpy()
    assets = df.symbol.to_numpy()
    for name, event, control, label in [
        ("joint_shock", state == 0, state != 0, "held"),
        ("exhaustion", (prev == 0) & (state == 2), (prev != 0) & (state == 2), "quiet"),
    ]:
        a, b = pairs(df, event, control)
        weeks = (df.decision.to_numpy()[a] + minute(START) + 3 * 1440) // 10080
        effects = []
        supported = len(a) >= 200 and len(set(weeks)) >= 30
        for tag in ("atr", "fixed"):
            y = df[label + "_" + tag].to_numpy(dtype=float)
            diff = y[a] - y[b]
            r = uncertainty(diff, weeks)
            r["by_asset"] = {
                s: float(diff[assets[a] == s].mean())
                if (assets[a] == s).any()
                else None
                for s in ("BTCUSDT", "ETHUSDT")
            }
            effects.append(r)
        rows.append(
            dict(
                theory=name,
                eligible=int(event.sum()),
                pairs=len(a),
                occupied_weeks=len(set(weeks)),
                adequate=supported,
                p=max(r["p"] for r in effects) if supported else 1.0,
                effects=effects,
                net_bp=uncertainty(df.net.to_numpy()[a], weeks),
                stress_net_bp=uncertainty(df.stress.to_numpy()[a], weeks),
                hold_bp=0,
            )
        )
    adjust(rows)
    for r in rows:
        yes = (
            r["adequate"]
            and r["by_q"] <= 0.05
            and all(
                e["ci95"][0] > 0
                and all(v is not None and v > 0 for v in e["by_asset"].values())
                for e in r["effects"]
            )
        )
        r["behavior_status"] = (
            "SUPPORTED" if yes else "FAIL" if r["adequate"] else "INCONCLUSIVE"
        )
    return rows


def run(folder):
    sealed(datetime.now(timezone.utc))
    if folder.exists():
        raise ValueError("Output exists; preserve the first evaluation")
    if hashlib.sha256(MODEL.read_bytes()).hexdigest() != MODEL_HASH:
        raise ValueError("Frozen states changed")
    model = json.loads(MODEL.read_text())
    assert model["feature_order"] == list(FEATURES)
    btc, bm = market_data("BTCUSDT")
    eth, em = market_data("ETHUSDT")
    df = pd.concat(
        [
            make_table("BTCUSDT", btc, eth, model),
            make_table("ETHUSDT", eth, btc, model),
        ],
        ignore_index=True,
    )
    result = evaluate(df)
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "experiment.json").write_text(
        json.dumps(
            dict(
                window=[START, END],
                model_sha256=MODEL_HASH,
                source_sha256=bm | em,
                theories=result,
            ),
            indent=2,
            allow_nan=False,
        )
        + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    try:
        run(args.out)
    except ValueError as exc:
        p.exit(2, str(exc) + "\n")
