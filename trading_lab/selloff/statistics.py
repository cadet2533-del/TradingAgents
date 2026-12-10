"""Within-episode probabilities with weekly resampling and honest historical scoring."""

import numpy as np
import pandas as pd
from trading_lab.futures.statistics import adjust
from .episodes import CLASSES, GROUPS


def week_indices(rows):
    return np.array(
        [(int(pd.Timestamp(r["utc"]).timestamp() // 86400) + 3) // 7 for r in rows], int
    )


def summarize(rows):
    y = np.array([r["label"] for r in rows])
    labels = np.array(CLASSES)
    mat = y[:, None] == labels
    counts = mat.sum(axis=0)
    n = len(y)
    weeks = week_indices(rows)
    nw = int(np.ptp(weeks)) + 1 if n else 0
    w = weeks - weeks.min() if n else weeks
    if nw:
        rng = np.random.default_rng(74619)
        selections = rng.integers(nw, size=(1999, nw))
        total = np.bincount(w, minlength=nw)[selections].sum(axis=1)
    levels = {}
    family = []
    for feature, names in GROUPS.items():
        levels[feature] = {}
        for name in names:
            mask = np.array([r[feature] == name for r in rows], bool)
            size = mask.sum()
            group = {}
            levels[feature][name] = dict(n=int(size), classes=group)
            if size:
                denom = np.bincount(w[mask], minlength=nw)[selections].sum(axis=1)
                ok = (denom > 0) & (total > 0)
            for i, cl in enumerate(CLASSES):
                k = int(mat[mask, i].sum())
                prob = k / size if size else None
                diff = prob - counts[i] / n if size else None
                rec = dict(n=k, probability=prob, delta=diff, ci95=None, p=1.0)
                if size and len(np.unique(w[mask])) >= 2 and len(np.unique(w)) >= 2:
                    a = np.bincount(w[mask], weights=mat[mask, i], minlength=nw)[
                        selections
                    ].sum(axis=1)
                    b = np.bincount(w, weights=mat[:, i], minlength=nw)[selections].sum(
                        axis=1
                    )
                    boot = a[ok] / denom[ok] - b[ok] / total[ok]
                    rec["ci95"] = np.quantile(boot, [0.025, 0.975]).tolist()
                    rec["p"] = min(
                        1.0,
                        (1 + np.sum(abs(boot - diff) >= abs(diff))) / (len(boot) + 1),
                    )
                group[cl] = rec
                family.append(rec)
    adjust(family)
    return dict(
        n=n,
        occupied_weeks=len(np.unique(weeks)),
        base={
            cl: dict(n=int(k), probability=k / n if n else None)
            for cl, k in zip(CLASSES, counts)
        },
        assets={
            asset: {cl: sum(r[asset + "_label"] == cl for r in rows) for cl in CLASSES}
            for asset in ("btc", "eth")
        },
        levels=levels,
    )


def forecasts(train, test):
    def count(group):
        return np.array([sum(r["label"] == c for r in group) for c in CLASSES])

    base = (count(train) + 1) / (len(train) + 3)
    y = np.array([[r["label"] == c for c in CLASSES] for r in test], float).reshape(
        -1, 3
    )

    def score(p):
        return float(np.mean(np.sum((p - y) ** 2, axis=1))) if len(test) else None

    result = {"base": score(base)}
    for f, levels in GROUPS.items():
        estimates = {}
        for v in levels:
            sub = [r for r in train if r[f] == v]
            estimates[v] = (count(sub) + 12 * base) / (len(sub) + 12)
        result[f] = score(np.array([estimates[r[f]] for r in test]).reshape(-1, 3))
    return result
