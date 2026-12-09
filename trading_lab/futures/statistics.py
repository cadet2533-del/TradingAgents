"""Cluster-aware inference for overlapping market events."""

import numpy as np
from scipy.stats import t as student


def adjust(entries):
    """Holm FWER and Benjamini-Hochberg FDR across the entire declared family."""
    n = len(entries)
    p = np.array([entry["p"] for entry in entries])
    order = np.argsort(p, kind="stable")
    holm = np.minimum(1, np.maximum.accumulate((n - np.arange(n)) * p[order]))
    bh = np.minimum(
        1, np.minimum.accumulate((n * p[order] / np.arange(1, n + 1))[::-1])[::-1]
    )
    by = np.minimum(1, bh * np.sum(1 / np.arange(1, n + 1)))
    for i, index in enumerate(order):
        entries[index]["holm_p"] = float(holm[i])
        entries[index]["bh_q"] = float(bh[i])
        entries[index]["by_q"] = float(by[i])


def cluster(counts, values):
    n = int(counts.sum())
    observed = counts > 0
    k = int(observed.sum())
    if not n:
        return None, 1.0, k
    mean = float(values.sum() / n)
    if k < 2:
        return mean, 1.0, k
    residuals = values[observed] - mean * counts[observed]
    se = float(np.sqrt(np.sum(residuals**2) * k / (k - 1)) / n)
    probability = float(student.sf(mean / se, k - 1)) if se else 1.0
    return mean, probability, k


def confidence(counts, values):
    if counts.sum() == 0:
        return None
    samples = np.random.default_rng(180309).integers(
        len(counts), size=(1999, len(counts))
    )
    n = counts[samples].sum(axis=1)
    observed = values[samples].sum(axis=1)[n > 0] / n[n > 0]
    return np.quantile(observed, [0.025, 0.975]).tolist()


def event_stats(
    data, mask_by_symbol, partition, sign, *, fund_return, fee, slip, weeks
):
    """Directional hit versus symbol-matched baseline, with weekly event clusters."""
    bins = max(1, int(weeks.max()) + 1)
    counts, excess, net = (np.zeros(bins) for _ in range(3))
    outcomes, expected = np.zeros(3), np.zeros(3)
    detail = []
    observed_returns = []
    for k, series in enumerate(data):
        eligible = partition & np.isfinite(series)
        baseline_data = series[eligible]
        if len(baseline_data):
            base = np.array(
                [
                    (baseline_data > 0).mean(),
                    (baseline_data < 0).mean(),
                    (baseline_data == 0).mean(),
                ]
            )
        else:
            base = np.zeros(3)
        mask = eligible & mask_by_symbol[k]
        chosen = series[mask]
        hits = np.array([(chosen > 0).sum(), (chosen < 0).sum(), (chosen == 0).sum()])
        signed = sign * chosen
        exit_ratio = 1 + chosen
        cost = slip * (1 + exit_ratio) + fee * (
            1 + sign * slip + exit_ratio * (1 - sign * slip)
        )
        realized = signed - cost - sign * fund_return[k, mask]
        selected_weeks = weeks[mask]
        counts += np.bincount(selected_weeks, minlength=bins)
        each_excess = (signed > 0).astype(float) - base[0 if sign > 0 else 1]
        excess += np.bincount(selected_weeks, weights=each_excess, minlength=bins)
        net += np.bincount(selected_weeks, weights=realized, minlength=bins)
        outcomes += hits
        expected += base * len(chosen)
        observed_returns.append(realized)
        detail.append(
            {
                "count": len(chosen),
                "up": float(hits[0] / len(chosen)) if len(chosen) else None,
                "down": float(hits[1] / len(chosen)) if len(chosen) else None,
                "flat": float(hits[2] / len(chosen)) if len(chosen) else None,
                "baseline_up": float(base[0]),
                "baseline_down": float(base[1]),
                "net_mean": float(realized.mean()) if len(realized) else None,
            }
        )
    edge, p, k = cluster(counts, excess)
    n = int(counts.sum())
    names = ("up", "down", "flat")
    combined = np.concatenate(observed_returns)
    return {
        "count": n,
        "weekly_blocks": k,
        "direction_excess": edge,
        "p": p if n >= 200 and k >= 30 else 1.0,
        "probabilities": dict(zip(names, (outcomes / n).tolist(), strict=True))
        if n
        else None,
        "baseline_probabilities": dict(zip(names, (expected / n).tolist(), strict=True))
        if n
        else None,
        "net_expectation": float(net.sum() / n) if n else None,
        "net_quantiles_05_50_95": np.quantile(combined, [0.05, 0.5, 0.95]).tolist()
        if n
        else None,
        "net_expectation_week_bootstrap_95ci": confidence(counts, net),
        "symbols": detail,
    }


def skill_test(y, probabilities, priors, week):
    loss = (
        np.square(probabilities).sum(axis=1)
        - 2 * probabilities[np.arange(len(y)), y]
        + 1
    )
    base_loss = np.square(priors).sum() - 2 * priors[y] + 1
    excess = base_loss - loss
    mean, p, k = cluster(np.bincount(week), np.bincount(week, weights=excess))
    hits = np.argmax(probabilities, axis=1) == y
    recalls = [hits[y == i].mean() for i in range(3) if (y == i).any()]
    return {
        "count": len(y),
        "balanced_accuracy": float(np.mean(recalls)),
        "brier": float(loss.mean()),
        "prior_brier": float(base_loss.mean()),
        "brier_improvement": mean,
        "p": p,
        "weekly_blocks": k,
    }
