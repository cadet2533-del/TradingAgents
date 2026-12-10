"""Frozen ablation of market, news, and social features."""

import argparse
import csv
import hashlib
import json
import os
from collections import Counter
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from trading_lab.futures.statistics import adjust
from trading_lab.g1_cycle.market import ORIGIN, load_market
from trading_lab.selloff.episodes import CLASSES, GROUPS, classify
from trading_lab.selloff.portfolio import simulate
from .archive import ROOT, EP, DOMAINS, utc, timestamp
from .chronology import join

VARIANTS = ("market", "market_news", "market_news_social")


def write_csv(path, rows, empty_keys):
    with path.open("w", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else empty_keys)
        wr.writeheader()
        wr.writerows(rows)


def features(w, e, variant):
    baseline = [
        np.log1p(e["volume_btc"]),
        np.log1p(e["volume_eth"]),
        e["flow_btc"],
        e["flow_eth"],
        *[int(e["leader"] == v) for v in GROUPS["leader"]],
    ]
    for channel, allowed in [
        ("n", variant != VARIANTS[0]),
        ("s", variant == VARIANTS[2]),
    ]:
        if allowed:
            for k in sorted(w):
                if k.startswith(channel + "_"):
                    baseline.append(
                        np.log1p(w[k]) if k.endswith(("_posts", "_reports")) else w[k]
                    )
    return baseline


def decide(probs):
    buy, fall = probs[:2]
    return (
        "buyers"
        if buy >= 0.45 and buy - fall >= 0.10
        else "sellers"
        if fall >= 0.45 and fall - buy >= 0.10
        else "mixed"
    )


def paired(a, b, weeks):
    d = a - b
    wk = weeks - weeks.min()
    n = int(wk.max()) + 1
    if len(set(weeks)) < 2:
        return dict(improvement=float(d.mean()), ci95=None, p=1.0)
    block_length = min(4, n)
    rng = np.random.default_rng(74619)
    starts = rng.integers(n, size=(4999, (n + block_length - 1) // block_length))
    ix = ((starts[:, :, None] + np.arange(block_length)) % n).reshape(len(starts), -1)[
        :, :n
    ]
    count = np.bincount(wk, minlength=n)[ix].sum(axis=1)
    s = np.bincount(wk, weights=d, minlength=n)[ix].sum(axis=1)
    draw = s[count > 0] / count[count > 0]
    mu = float(d.mean())
    return dict(
        improvement=mu,
        ci95=np.quantile(draw, [0.025, 0.975]).tolist(),
        p=float((1 + np.sum(draw - mu >= mu)) / (len(draw) + 1)),
    )


def model_eval(exposures, markets):
    pairs = [p for p in exposures.values() if p[0]["common"]]
    e = [p[1] for p in pairs]
    train = np.array([v["utc"] < "2025" for v in e], bool)
    hold = ~train
    y = np.array([CLASSES.index(r["label"]) for r in e], int)
    result = dict(
        train=int(train.sum()),
        test=int(hold.sum()),
        classes=list(CLASSES),
        variants={},
        contrasts={},
    )
    predictions = []
    if len(set(y[train])) < 3 or not hold.any():
        result["status"] = "INCONCLUSIVE"
        return result, predictions
    weeks = np.array([(timestamp(r["utc"]) // 86400 + 3) // 7 for r in e])[hold]
    obs = np.eye(3)[y[hold]]
    losses = {}
    test_rows = [r for r, t in zip(e, hold) if t]
    masked = [p[0] for p, t in zip(pairs, hold) if t]
    result["test_weeks"] = len(set(weeks))
    result["test_dates"] = [test_rows[0]["utc"], test_rows[-1]["utc"]]
    result["test_class_counts"] = dict(Counter(r["label"] for r in test_rows))
    result["exposed_test"] = {
        key: sum(w[key] > 0 for w in masked)
        for key in ("news_observed", "social_observed")
    }
    result["test_assumptions"] = (
        "Chronological retrospective scoring on the same covered episodes"
    )
    result["status"] = "MEASURED"
    for variant in VARIANTS:
        x = np.array([features(w, r, variant) for w, r in pairs])
        model = make_pipeline(
            StandardScaler(),
            LogisticRegression(C=1.0, max_iter=2000, random_state=74619),
        )
        model.fit(x[train], y[train])
        assert model.classes_.tolist() == [0, 1, 2]
        probs = model.predict_proba(x[hold])
        score = ((probs - obs) ** 2).sum(axis=1)
        losses[variant] = score
        action_rows = [dict(r, flow=decide(p)) for r, p in zip(test_rows, probs)]
        book = simulate(markets, action_rows, ORIGIN)
        stress = simulate(markets, action_rows, ORIGIN, 2)
        result["variants"][variant] = dict(
            brier=float(score.mean()),
            log_loss=float(-np.log(probs[np.arange(len(probs)), y[hold]]).mean()),
            accuracy=float((probs.argmax(axis=1) == y[hold]).mean()),
            brier_when_exposed={
                k: (float(score[mask].mean()) if mask.any() else None)
                for k in ("news_observed", "social_observed")
                if (mask := np.array([w[k] > 0 for w in masked])).size
            },
            individual_asset_brier={
                asset: float(
                    (
                        (
                            probs
                            - np.eye(3)[
                                [CLASSES.index(r[asset + "_label"]) for r in test_rows]
                            ]
                        )
                        ** 2
                    )
                    .sum(axis=1)
                    .mean()
                )
                for asset in ("btc", "eth")
            },
            base=book,
            stress=stress,
        )
        for r, pr, act in zip(test_rows, probs, action_rows):
            predictions.append(
                dict(
                    utc=r["utc"],
                    variant=variant,
                    label=r["label"],
                    p_bounce=pr[0],
                    p_fall=pr[1],
                    p_quiet=pr[2],
                    signal=act["flow"],
                )
            )
    for a, b in zip(VARIANTS, VARIANTS[1:]):
        result["contrasts"][b + "_vs_" + a] = paired(losses[a], losses[b], weeks)
    adjust(list(result["contrasts"].values()))
    for a, b in zip(VARIANTS, VARIANTS[1:]):
        contrast = result["contrasts"][b + "_vs_" + a]
        for mode in ("base", "stress"):
            contrast[mode + "_net_delta_usdt"] = (
                result["variants"][b][mode]["net_usdt"]
                - result["variants"][a][mode]["net_usdt"]
            )
    return result, predictions


def coverage(joined):
    out = {}
    windows = joined["windows"]
    existing = [w for w in windows if w["type"] == "episode"]
    sources = list(DOMAINS) + ["bitcoin-core-dev", "federalreserve.gov/FOMC"]
    for k in ["all", *map(str, range(2023, 2027))]:
        a = [w for w in existing if k == "all" or w["decision_utc"].startswith(k)]
        out[k] = {
            "episodes": len(a),
            "complete_shards": sum(w["gkg_files_ok"] for w in a),
            "verified_news": sum(w["news_coverage"] for w in a),
            "verified_social": sum(w["social_coverage"] for w in a),
            "missing_onset": sum(not w["onset_utc"] for w in a),
            "common": sum(w["common"] for w in a),
        }
        sel = [w for w in a if w["common"]]
        out[k].update(
            with_news=sum(w["news_observed"] > 0 for w in sel),
            with_social=sum(w["social_observed"] > 0 for w in sel),
            with_both=sum(
                w["news_observed"] > 0 and w["social_observed"] > 0 for w in sel
            ),
        )
    inventory = {}
    for src in sources:
        a = [x for x in joined["good"] if x["source"] == src]
        z = sorted(x["available"] for x in a)
        inventory[src] = dict(
            qualified_in_sample=len(a),
            observed_first_utc=utc(z[0]) if z else None,
            observed_last_utc=utc(z[-1]) if z else None,
            months=sorted({utc(t)[:7] for t in z}),
            example_link=a[0]["url"] if a else None,
            months_without_qualified_observations=sorted(
                {
                    f"{year}-{month:02}"
                    for year in range(2023, 2027)
                    for month in range(1, 13)
                    if (year, month) < (2026, 12)
                }
                - {utc(t)[:7] for t in z}
            ),
        )
    return out, inventory


def run(folder):
    folder.mkdir(parents=True, exist_ok=True)
    data = join(ROOT / "news/archive")
    markets = [load_market(s)[0] for s in ("BTCUSDT", "ETHUSDT")]
    missing = [m.missing for m in markets]
    for t, (window, _) in data["exposures"].items():
        minute = t // 60 - ORIGIN
        window["complete_price_path"] = all(
            v[minute + 33] == v[minute + 1] for v in missing
        )
        window["common"] &= window["complete_price_path"]
    for w in data["windows"]:
        w.setdefault("complete_price_path", None)
    model, pred = model_eval(data["exposures"], markets)
    windows, inventory = coverage(data)
    controls = []
    for r in sorted(data["calendar_news"], key=lambda x: x["available"]):
        t = (r["available"] + 59) // 60 - ORIGIN
        if not (0 <= t and t + 30 < len(markets[0].data)) or not all(
            v[t + 31] == v[t] for v in missing
        ):
            continue
        returns = [float(1e4 * (m.data[t + 30, 0] / m.data[t, 0] - 1)) for m in markets]
        bp = sum(returns) / 2
        controls.append(
            dict(
                available_utc=utc(r["available"]),
                price_from_utc=utc((t + ORIGIN) * 60),
                source=r["source"],
                url=r["url"],
                btc_bp=returns[0],
                eth_bp=returns[1],
                basket_bp=bp,
                label=classify(bp),
            )
        )
    for w in data["windows"]:
        t = timestamp(w["decision_utc"]) // 60 - ORIGIN
        for i, k in enumerate(("btc", "eth")):
            w[k + "_entry"] = float(markets[i].data[t + 1, 0])
            w[k + "_exit"] = float(markets[i].data[t + 31, 0])
            w[k + "_30m_bp"] = 1e4 * (w[k + "_exit"] / w[k + "_entry"] - 1)
        if w["type"] == "episode":
            e = data["exposures"][timestamp(w["decision_utc"])][1]
            np.testing.assert_allclose(
                (w["btc_30m_bp"] + w["eth_30m_bp"]) / 2, e["basket_bp"]
            )
            w["label"] = e["label"]
        else:
            w["label"] = classify((w["btc_30m_bp"] + w["eth_30m_bp"]) / 2)
    write_csv(folder / "coverage.csv", data["windows"], ["decision_utc"])
    write_csv(folder / "chronology.csv", data["timeline"], ["decision_utc", "url"])
    write_csv(folder / "publication_controls.csv", controls, ["url", "label"])
    write_csv(
        folder / "excluded_publications.csv", data["bad_sources"], ["url", "reason"]
    )
    write_csv(folder / "predictions.csv", pred, ["utc", "variant"])
    table = []
    for name, m in model["variants"].items():
        table.append(
            dict(
                variant=name,
                train=model["train"],
                test=model["test"],
                brier=m["brier"],
                log_loss=m["log_loss"],
                accuracy=m["accuracy"],
                baskets=m["base"]["baskets"],
                fees=m["base"]["costs_usdt"]["fees"],
                spread=m["base"]["costs_usdt"]["spread"],
                slippage=m["base"]["costs_usdt"]["slippage"],
                funding=m["base"]["costs_usdt"]["funding"],
                net_usdt=m["base"]["net_usdt"],
                balance=m["base"]["final"],
                drawdown_pct=m["base"]["max_drawdown_pct"],
                stress_net_usdt=m["stress"]["net_usdt"],
            )
        )
    write_csv(folder / "comparison.csv", table, ["variant"])

    def digest(p):
        return hashlib.sha256(p.read_bytes()).hexdigest()

    report = dict(
        code=os.getenv("GITHUB_SHA"),
        ci=os.getenv("GITHUB_RUN_ID"),
        protocol_sha256=digest(Path(__file__).with_name("PROTOCOL.md")),
        episodes_sha256=digest(EP),
        archive_sha256={
            p.name: digest(p) for p in sorted((ROOT / "news/archive").glob("*.json"))
        },
        coverage=windows,
        source_inventory=inventory,
        control_outcomes=Counter(r["label"] for r in controls),
        excluded_reasons=Counter(r["reason"] for r in data["bad_sources"]),
        gkg_status=Counter(
            "ok" if r["ok"] else r["error"] for r in data["gkg"].values()
        ),
        irc_status=Counter(
            "ok" if r["ok"] else r["error"] for r in data["irc"].values()
        ),
        model=model,
    )
    (folder / "report.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    run(p.parse_args().out)
