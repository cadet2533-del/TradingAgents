"""Causal observations and separate retrospective wave/path labels."""

import numpy as np
import pandas as pd

from trading_lab.futures.features import bars_for
from trading_lab.g1_cycle.market import ORIGIN, outcome
from trading_lab.futures.archive import minute

CUTS = [
    minute(x) - ORIGIN for x in ("2023-01-01", "2025-01-01", "2026-01-01", "2026-12-01")
]
WINDOWS = ("2023-24", "2025", "2026-01_to_11")
FEATURES = (
    "velocity5",
    "impulse30",
    "impulse120",
    "acceleration5",
    "drawdown60",
    "rebound60",
    "atr_bp",
    "volume_ratio",
    "flow5",
    "flow30",
    "peer5",
    "peer30",
    "prior_peer5",
    "funding_bp",
)
LABELS = (
    "held_up",
    "rejected_up",
    "held_down",
    "rejected_down",
    "no_breach",
    "ambiguous",
)


def inputs(market, peer, releases):
    b = bars_for(market.data, 5)
    c = b.close
    p = peer.close
    prev = c.shift()
    tr = pd.concat(
        [b.high - b.low, (b.high - prev).abs(), (b.low - prev).abs()], axis=1
    ).max(axis=1, skipna=False)
    atr = tr.shift().rolling(14).mean().replace(0, np.nan)
    hi = b.high.shift().rolling(12).max()
    lo = b.low.shift().rolling(12).min()
    v = (c - prev) / atr
    flow = 2 * b.taker / b.volume.replace(0, np.nan) - 1
    dec = 5 * (np.arange(len(c)) + 1)
    # Strictly earlier funding settlements only. Reconstruct the rate from the archived cash flow.
    fi = np.searchsorted(market.funding_ms, dec * 60000, side="left") - 1
    funding = np.full(len(c), np.nan)
    has = fi >= 0
    rates = np.diff(market.cum_funding) / market.data[market.funding_ms // 60000, 0]
    funding[has] = 1e4 * rates[fi[has]]
    ri = np.searchsorted(releases, dec, side="right") - 1
    age = np.full(len(c), np.nan)
    has = ri >= 0
    age[has] = dec[has] - releases[ri[has]]
    bp = 1e4 * atr / prev
    f = pd.DataFrame(
        dict(
            velocity5=v,
            impulse30=c.diff(6) / atr,
            impulse120=c.diff(24) / atr,
            acceleration5=v.diff(),
            drawdown60=(c - hi) / atr,
            rebound60=(c - lo) / atr,
            atr_bp=bp,
            volume_ratio=b.volume
            / b.volume.shift().rolling(288).median().replace(0, np.nan),
            flow5=flow,
            flow30=2
            * b.taker.rolling(6).sum()
            / b.volume.rolling(6).sum().replace(0, np.nan)
            - 1,
            peer5=1e4 * np.log(p / p.shift()),
            peer30=1e4 * np.log(p / p.shift(6)),
            prior_peer5=1e4 * np.log(p.shift() / p.shift(2)),
            funding_bp=funding,
        )
    )
    f["decision"] = dec
    f["atr"] = atr
    f["high_vol"] = bp > bp.shift().rolling(288, min_periods=288).median()
    f["outside_up"] = c > hi
    f["outside_down"] = c < lo
    f["failed_up"] = (b.high > hi) & (c <= hi)
    f["failed_down"] = (b.low < lo) & (c >= lo)
    f["news_age"] = age
    f["news"] = (age >= 5) & (age <= 30)
    f["warm"] = bp.shift().rolling(288).count() == 288
    return f, b


def quantiles(a):
    a = np.asarray(a)
    return np.quantile(a, [0.05, 0.5, 0.95]).tolist() if a.size else None


def pivot_legs(b, f):
    out = {}
    for w, start, end in zip(WINDOWS, CUTS[:-1], CUTS[1:], strict=True):
        a = f.atr.to_numpy()
        c = b.close.to_numpy()
        d = f.decision.to_numpy()
        legs = []
        direction = 0
        last = None
        ext = None
        # When initializing, choose the first established direction then discard the unconfirmed initial leg.
        for i in np.flatnonzero((d > start) & (d < end)):
            if not np.isfinite(a[i] + c[i]):
                direction = 0
                last = ext = None
                continue
            if ext is None:
                ext = i
                continue
            if direction == 0:
                if abs(c[i] - c[ext]) >= 2 * a[i]:
                    direction = int(np.sign(c[i] - c[ext]))
                    ext = i
                continue
            if direction * (c[i] - c[ext]) >= 0:
                ext = i
            elif direction * (c[ext] - c[i]) >= 2 * a[i]:
                if last is not None:
                    legs.append(
                        (
                            1e4 * abs(c[ext] / c[last] - 1),
                            int(d[ext] - d[last]),
                            int(d[i] - d[ext]),
                            direction,
                            int(f.high_vol.iat[ext]),
                        )
                    )
                last, ext = ext, i
                direction = -direction

        def group(rows):
            return dict(
                n=len(rows),
                size_bp_q05_50_95=quantiles([x[0] for x in rows]),
                duration_min_q05_50_95=quantiles([x[1] for x in rows]),
                confirmation_delay_min_q05_50_95=quantiles([x[2] for x in rows]),
            )

        out[w] = {
            "all": group(legs),
            "up": group([x for x in legs if x[3] > 0]),
            "down": group([x for x in legs if x[3] < 0]),
            "high_vol": group([x for x in legs if x[4]]),
            "low_vol": group([x for x in legs if not x[4]]),
        }
    return out


def cash(market, entry, exit_, fill, side, mult, intraminute):
    price = market.data[:, 0]
    ratio = fill / price[entry]
    start = np.searchsorted(market.funding_ms, entry * 60000, side="right")
    stop = np.searchsorted(market.funding_ms, exit_ * 60000, side="right")
    fund = side * (market.cum_funding[stop] - market.cum_funding[start])
    last = np.searchsorted(market.funding_ms, (exit_ + 1) * 60000, side="left")
    # An intraminute price hit has no tick time. Include any adverse funding in its remaining minute.
    fund += intraminute * np.maximum(
        0, side * (market.cum_funding[last] - market.cum_funding[stop])
    )
    friction = 3 * mult * (1 + ratio) + 5 * mult * (
        1 + side * 0.0003 * mult + ratio * (1 - side * 0.0003 * mult)
    )
    return 1e4 * (side * (ratio - 1) - fund / price[entry]) - friction


def paths(market, f, grid, side, mult):
    decision = f.decision.to_numpy()[grid]
    entry = decision + mult
    price = market.data[:, 0]
    base = price[entry]
    atr = f.atr.to_numpy()[grid]
    n = len(grid)
    cap = entry + 30
    way = np.full(n, 4, np.int8)
    hi = base.copy()
    lo = base.copy()
    barriers = np.zeros(n, np.int8)
    time_exit = cap.copy()
    trail_exit = cap.copy()
    fill = price[cap].copy()
    trail_fill = fill.copy()
    intr = np.zeros(n, bool)
    tintr = intr.copy()
    stop = base - side * atr
    target = base + 2 * side * atr
    trail = stop.copy()
    velocity = f.velocity5.to_numpy()
    flow = f.flow5.to_numpy()
    for j in range(30):
        t = entry + j
        opened, high, low = market.data[t, :3].T
        hi = np.maximum(hi, high)
        lo = np.minimum(lo, low)
        up = high >= base + 2 * atr
        down = low <= base - 2 * atr
        unknown = way == 4
        # The opening print determines first passage on a gap. Intraminute ties stay ambiguous.
        gu = opened >= base + 2 * atr
        gd = opened <= base - 2 * atr
        way[unknown & up & (~down | gu)] = 0
        way[unknown & down & (~up | gd)] = 2
        way[unknown & up & down & ~gu & ~gd] = 5
        worst = np.where(side > 0, low, high)
        best = np.where(side > 0, high, low)
        hit_stop = side * (worst - stop) <= 0
        hit_target = side * (best - target) >= 0
        gap_target = side * (opened - target) >= 0
        gap_stop = side * (opened - stop) <= 0
        winner = (hit_target & ~hit_stop) | gap_target
        unassigned = barriers == 0
        barriers[unassigned & winner] = 1
        barriers[unassigned & hit_stop & ~winner] = -1
        # An exit decision is known only at a completed five-minute boundary plus the scenario latency.
        clock = t - mult
        ix = clock // 5 - 1
        signal = (
            (clock > decision)
            & (clock % 5 == 0)
            & (side * velocity[ix] < 0)
            & (side * flow[ix] < 0)
        )
        live = time_exit == cap
        leave = live & signal
        time_exit[leave] = t[leave]
        fill[leave] = opened[leave]
        stop_hit = live & ~signal & hit_stop & ~winner
        target_hit = live & ~signal & winner
        bad_fill = np.where(gap_stop, opened, stop)
        time_exit[stop_hit] = t[stop_hit]
        fill[stop_hit] = bad_fill[stop_hit]
        intr[stop_hit] = ~gap_stop[stop_hit]
        time_exit[target_hit] = t[target_hit]
        fill[target_hit] = target[target_hit]
        intr[target_hit] = ~gap_target[target_hit]
        thit = (trail_exit == cap) & (side * (worst - trail) <= 0)
        gap = side * (opened - trail) <= 0
        tf = np.where(gap, opened, trail)
        trail_exit[thit] = t[thit]
        trail_fill[thit] = tf[thit]
        tintr[thit] = ~gap[thit]
        trail = np.where(
            side > 0, np.maximum(trail, hi - atr), np.minimum(trail, lo + atr)
        )
    way[(way == 0) & (price[cap] < base + atr)] = 1
    way[(way == 2) & (price[cap] > base - atr)] = 3
    fixed = outcome(market, entry, 30, side, mult)
    return dict(
        label=way,
        raw=fixed.raw,
        fixed=fixed.net,
        dynamic=cash(market, entry, time_exit, fill, side, mult, intr),
        trailing=cash(market, entry, trail_exit, trail_fill, side, mult, tintr),
        target_first=barriers == 1,
        stop_first=barriers == -1,
        mfe=1e4 * np.where(side > 0, hi / base - 1, 1 - lo / base),
        mae=1e4 * np.where(side > 0, lo / base - 1, 1 - hi / base),
        gross_capture=1e4 * side * (fill / base - 1),
        funding=fixed.funding_cost,
        friction=fixed.fee + fixed.spread + fixed.slip,
    )
