"""Reconstruct frozen state-0 timestamps and one observable start per joint selloff."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from trading_lab.discovery.observations import FEATURES, inputs
from trading_lab.futures.features import bars_for

MODEL = Path("trading_lab/results/discovery/states.json")
PIN = "88f4170d44b115b5a551ac60bd466e676c29e7cbc11dbb4d1a9f213d2828db1f"
GROUPS = {
    "volume": ["under2", "2_to_4", "at_least4"],
    "flow": ["sellers", "mixed", "buyers"],
    "leader": [
        "BTC_first",
        "ETH_first",
        "same_minute",
        "only_BTC",
        "only_ETH",
        "neither",
    ],
}
CLASSES = ("bounce", "fall", "quiet")


def first_cross(data, t, atr):
    start = t - 30
    hit = np.flatnonzero(data[start:t, 3] <= data[start, 0] - atr)
    return int(hit[0] + 1) if hit.size else None


def leader(a, b):
    if a is None:
        return "neither" if b is None else "only_ETH"
    if b is None:
        return "only_BTC"
    return "same_minute" if a == b else "BTC_first" if a < b else "ETH_first"


def classify(bp):
    return "bounce" if bp > 16 else "fall" if bp < -16 else "quiet"


def reconstruct(markets, origin_min, boundaries, first_scored):
    if hashlib.sha256(MODEL.read_bytes()).hexdigest() != PIN:
        raise ValueError("Frozen states changed")
    model = json.loads(MODEL.read_text())
    centers = np.array(model["centroids_z"])
    assert model["feature_order"] == list(FEATURES)
    frames = []
    masks = []
    states = []
    for i, m in enumerate(markets):
        frame, _ = inputs(m, bars_for(markets[1 - i].data, 5), np.array([], int))
        t = frame.decision.to_numpy()
        end = np.take(
            boundaries,
            np.minimum(
                len(boundaries) - 1, np.searchsorted(boundaries, t, side="right")
            ),
        )
        x = frame[list(FEATURES)].to_numpy()
        complete = frame.warm.to_numpy() & np.isfinite(x).all(axis=1) & (t % 30 == 0)
        state = np.full(len(frame), -1)
        z = np.clip((x[complete] - model["mean"]) / model["std"], -5, 5)
        state[complete] = np.argmin(
            ((z[:, None, :] - centers) ** 2).sum(axis=2), axis=1
        )
        mask = complete & (t + 32 < end)
        ix = np.flatnonzero(mask)
        mask[ix] &= m.missing[t[ix] + 33] == m.missing[t[ix]]
        frames.append(frame)
        masks.append(mask)
        states.append(state)
    raw_state = int(
        sum(np.sum((s == 0) & m & (t >= first_scored)) for s, m in zip(states, masks))
    )
    raw_joint = (
        ((states[0] == 0) | (states[1] == 0))
        & (frames[0].impulse30.to_numpy() < 0)
        & (frames[1].impulse30.to_numpy() < 0)
    )
    # Cluster using only what was already observable, including warm-up and split boundary minutes.
    raw_ids = np.flatnonzero(raw_joint)
    starts = raw_ids[np.diff(t[raw_ids], prepend=-(10**9)) >= 360]
    joint_mask = masks[0] & masks[1] & (t >= first_scored)
    eligible = starts[joint_mask[starts]]
    rows = describe(markets, origin_min, frames, t, eligible, states)
    return rows, dict(
        original_state0_rows=raw_state,
        joint_half_hours=int((raw_joint & joint_mask).sum()),
        episode_starts=len(rows),
    )


def describe(markets, origin_min, frames, t, eligible, states=None):
    rows = []
    for j in eligible:
        d = int(t[j])
        f = [p.iloc[j] for p in frames]
        vr = float(np.mean([v.volume_ratio for v in f]))
        imbalance = float(np.mean([v.flow5 for v in f]))
        cross = [
            first_cross(m.data, d, fr.atr.iat[j - 6]) for m, fr in zip(markets, frames)
        ]
        ret = [float(1e4 * (m.data[d + 31, 0] / m.data[d + 1, 0] - 1)) for m in markets]
        bp = sum(ret) / 2
        rows.append(
            dict(
                utc=pd.Timestamp((d + origin_min) * 60, unit="s", tz="UTC").isoformat(),
                t=d,
                state_btc=int(states[0][j]) if states is not None else None,
                state_eth=int(states[1][j]) if states is not None else None,
                volume_ratio=vr,
                volume_btc=float(f[0].volume_ratio),
                volume_eth=float(f[1].volume_ratio),
                imbalance=imbalance,
                flow_btc=float(f[0].flow5),
                flow_eth=float(f[1].flow5),
                volume="under2" if vr < 2 else "2_to_4" if vr < 4 else "at_least4",
                flow="sellers"
                if imbalance <= -0.2
                else "buyers"
                if imbalance >= 0.2
                else "mixed",
                cross_btc=cross[0],
                cross_eth=cross[1],
                leader=leader(*cross),
                basket_bp=bp,
                btc_bp=ret[0],
                eth_bp=ret[1],
                label=classify(bp),
                btc_label=classify(ret[0]),
                eth_label=classify(ret[1]),
            )
        )
    return rows
