"""Certify existing frozen labels for every possible funding input, without imputing it."""

import hashlib
import json
import numpy as np
import pandas as pd
from trading_lab.discovery.observations import FEATURES, inputs
from trading_lab.futures.features import bars_for
from .episodes import MODEL, PIN, describe
from .statistics import summarize


def membership(z, centers):
    """Squared distance to state 0 minus distance to each other state is affine in funding."""
    nonfund = ((z[:, None, :] - centers[None, :, :-1]) ** 2).sum(axis=2)
    intercept = (
        nonfund[:, :1] - nonfund[:, 1:] + centers[0, -1] ** 2 - centers[1:, -1] ** 2
    )
    slope = 2 * (centers[1:, -1] - centers[0, -1])
    lower = np.full(len(z), -5.0)
    upper = np.full(len(z), 5.0)
    possible = np.ones(len(z), bool)
    for i, b in enumerate(slope):
        if b > 0:
            upper = np.minimum(upper, -intercept[:, i] / b)
        elif b < 0:
            lower = np.maximum(lower, -intercept[:, i] / b)
        else:
            possible &= intercept[:, i] <= 1e-10
    must = (intercept + 5 * abs(slope) < -1e-10).all(axis=1)
    may = possible & (lower <= upper + 1e-10)
    return must, may


def certified(markets, origin, first):
    assert hashlib.sha256(MODEL.read_bytes()).hexdigest() == PIN
    model = json.loads(MODEL.read_text())
    centers = np.array(model["centroids_z"])
    assert FEATURES[-1] == "funding_bp"
    frames = []
    musts = []
    mays = []
    for i, m in enumerate(markets):
        f, _ = inputs(m, bars_for(markets[1 - i].data, 5), np.array([], int))
        t = f.decision.to_numpy()
        ix = np.flatnonzero(
            f.warm.to_numpy()
            & (t % 30 == 0)
            & np.isfinite(f[list(FEATURES[:-1])].to_numpy()).all(axis=1)
        )
        x = f[list(FEATURES[:-1])].to_numpy()[ix]
        z = np.clip((x - model["mean"][:-1]) / model["std"][:-1], -5, 5)
        must, may = membership(z, centers)
        # November quotes are only a warm-up. Its funding stream is known exactly.
        past = t[ix] < first
        known = np.clip(
            (f.funding_bp.to_numpy()[ix[past]] - model["mean"][-1]) / model["std"][-1],
            -5,
            5,
        )
        state = np.argmin(
            ((np.column_stack((z[past], known))[:, None, :] - centers) ** 2).sum(
                axis=2
            ),
            axis=1,
        )
        must[past] = may[past] = state == 0
        a = np.zeros(len(t), bool)
        b = a.copy()
        a[ix] = must
        b[ix] = may
        musts.append(a)
        mays.append(b)
        frames.append(f)
    down = (frames[0].impulse30.to_numpy() < 0) & (frames[1].impulse30.to_numpy() < 0)
    must = (musts[0] | musts[1]) & down
    may = (mays[0] | mays[1]) & down

    def clear(flags):
        return (
            pd.Series(flags.astype(int))
            .shift(1, fill_value=0)
            .rolling(71, min_periods=1)
            .max()
            .to_numpy()
            == 0
        )  # 5..355 minutes, 360 is eligible

    valid = (t >= first) & (t + 32 < len(markets[0].data))
    sure = np.flatnonzero(valid & must & clear(may))
    maybe = np.flatnonzero(valid & may & clear(must))
    rows = describe(markets, origin, frames, t, sure)
    extras = np.setdiff1d(maybe, sure)
    maybe_rows = describe(markets, origin, frames, t, extras)
    return dict(
        certified_episode_count=len(rows),
        possible_extra_timestamps=len(extras),
        episodes=rows,
        possible_extra_rows=maybe_rows,
        summary=summarize(rows),
        source_of_funding="Unavailable. December membership proven for all clipped funding values in [-5,+5]. No carry-forward used in certification.",
        full_funding_adjusted_portfolio=None,
    )
