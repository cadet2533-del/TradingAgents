"""Reconcile the published ablation, independently check its base fills and audit new archives."""

import argparse
import csv
import itertools
import json
from bisect import bisect_left
from collections import Counter, defaultdict
from math import isclose
from pathlib import Path
from statistics import mean

from trading_lab.selloff.episodes import CLASSES, classify

from .archive import EP, MEDIA, ROOT, canonical, digest, domain_of, timestamp, utc
from .chronology import join
from .compare import VARIANTS
from .supplement import END, OUT, START, save
from .verify import verify

BASE = ROOT / "news"
PINS = {
    EP: "1edce0b22c6d61cbcbef915993e3c74c520d787956915abe7edbd7ded4a5b7ce",
    BASE
    / "coverage.csv": "f812782bf41c137670f188a2db060f619fecb8433186bd5f01a9e0d324f014d0",
    BASE
    / "predictions.csv": "9294ef31acccdd14808fa467d43111fb394a5e95afa4e6ff92b027252c770e5d",
    BASE
    / "report.json": "69e01d4c1fb7df725d95a926612f77be5e6246ccf3352f5ef1d98e56557f7ab7",
}


def table(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def check(ok, detail):
    if not ok:
        raise ValueError(detail)


def close(x, y):
    check(isclose(x, y, abs_tol=1e-8, rel_tol=1e-10), (x, y))


def inputs():
    for path, sha in PINS.items():
        check(digest(path.read_bytes()) == sha, path)
    verify(BASE)
    report = json.loads((BASE / "report.json").read_text())
    check(
        digest(Path(__file__).with_name("PROTOCOL.md").read_bytes())
        == report["protocol_sha256"],
        "protocol",
    )
    data = join(BASE / "archive")
    rows = {
        r["decision_utc"]: r
        for r in table(BASE / "coverage.csv")
        if r["type"] == "episode"
    }
    check(len(rows) == len(data["exposures"]) == 1784, "episode count")
    for t, (w, e) in data["exposures"].items():
        r = rows[utc(t)]
        check(START <= t < END and utc(t) == e["utc"], t)
        for k, v in w.items():
            value = (v and r["complete_price_path"] == "True") if k == "common" else v
            check(r[k] == ("" if value is None else str(value)), (t, k))
        for leg in ("btc", "eth"):
            ret = 1e4 * (float(r[leg + "_exit"]) / float(r[leg + "_entry"]) - 1)
            close(ret, e[leg + "_bp"])
            close(ret, float(r[leg + "_30m_bp"]))
            check(classify(ret) == e[leg + "_label"], t)
        close((e["btc_bp"] + e["eth_bp"]) / 2, e["basket_bp"])
        check(classify(e["basket_bp"]) == e["label"] == r["label"], t)
    original = table(BASE / "chronology.csv")
    check(len(original) == len(data["timeline"]), "timeline length")
    for r, w in zip(original, data["timeline"], strict=True):
        check(r == {k: str(v) for k, v in w.items()}, r["url"])
    controls = table(BASE / "publication_controls.csv")
    for r in controls:
        check(
            0 <= timestamp(r["price_from_utc"]) - timestamp(r["available_utc"]) < 60,
            r["url"],
        )
        close(mean(float(r[k + "_bp"]) for k in ("btc", "eth")), float(r["basket_bp"]))
        check(classify(float(r["basket_bp"])) == r["label"], r["url"])
    return rows, original, report["model"]


def reconcile(model, rows, signals):
    # Rebuild both legs from published opens, exits and previous equity.
    book = model["base"]
    gross = fee = spread = slip = 0.0
    nav = 10000.0
    for trade in book["ledger"]:
        r = rows[trade["utc"]]
        side = trade["side"]
        check(
            signals[trade["utc"]] == ("buyers" if side == 1 else "sellers"),
            trade["utc"],
        )
        check(sorted(x["asset"] for x in trade["legs"]) == ["BTC", "ETH"], "legs")
        for leg in trade["legs"]:
            a = leg["asset"].lower()
            price = float(r[a + "_entry"])
            exit_price = leg["exit"]
            quantity = 0.15 * nav / price
            if leg["reason"] == "time":
                check(leg["minute"] == 30, "horizon")
                close(exit_price, float(r[a + "_exit"]))
            else:
                check(leg["reason"] == "stop" and 0 <= leg["minute"] <= 30, "stop")
                check(side * (exit_price / price - 1) <= -0.01 + 1e-10, "stop price")
            gross += quantity * side * (exit_price - price)
            fee += (
                quantity
                * 0.0005
                * (price * (1 + side * 0.0003) + exit_price * (1 - side * 0.0003))
            )
            spread += quantity * 0.0001 * (price + exit_price)
            slip += quantity * 0.0002 * (price + exit_price)
        nav += trade["pnl"]
        close(nav, trade["equity"])
    close(nav, book["final"])
    close(gross, book["gross_usdt"])
    for k, value in {"fees": fee, "slippage": slip, "spread": spread}.items():
        close(book["costs_usdt"][k], value)
    close(10000 + gross - fee - spread - slip - nav, book["costs_usdt"]["funding"])


def frozen(rows, original, model, folder):
    later = [t for t, w in rows.items() if t >= "2025" and w["common"] == "True"]
    forecasts = table(BASE / "predictions.csv")
    comparison = []
    changes = []
    previous = None
    for name in VARIANTS:
        probs = [r for r in forecasts if r["variant"] == name]
        check([r["utc"] for r in probs] == later, "mismatched predictions")
        signals = {p["utc"]: p["signal"] for p in probs}
        comp = model["variants"][name]
        reconcile(comp, rows, signals)
        parts = {
            k: mean((float(p["p_" + k]) - (p["label"] == k)) ** 2 for p in probs)
            for k in CLASSES
        }
        close(sum(parts.values()), comp["brier"])
        book = comp["base"]
        costs = sum(book["costs_usdt"].values())
        comparison.append(
            dict(
                variant=name,
                train=model["train"],
                test=len(later),
                **{"brier_" + k: v for k, v in parts.items()},
                brier=comp["brier"],
                log_loss=comp["log_loss"],
                accuracy=comp["accuracy"],
                baskets=book["baskets"],
                gross=book["gross_usdt"],
                **book["costs_usdt"],
                total_costs=costs,
                net=book["net_usdt"],
                final=book["final"],
                drawdown_pct=book["max_drawdown_pct"],
                stress_net=comp["stress"]["net_usdt"],
            )
        )
        if previous:
            before, after = comparison[-2:]
            p = model["contrasts"][name + "_vs_" + before["variant"]]
            delta = {
                k: after[k] - before[k]
                for k in ("gross", "total_costs", "net", "stress_net")
            }
            close(delta["net"], p["base_net_delta_usdt"])
            close(delta["stress_net"], p["stress_net_delta_usdt"])
            changes.append(
                dict(
                    addition=name,
                    relative_to=before["variant"],
                    changed_signals=sum(signals[t] != previous[t] for t in later),
                    brier_improvement=p["improvement"],
                    lo=p["ci95"][0],
                    hi=p["ci95"][1],
                    by_q=p["by_q"],
                    **{"delta_" + k: v for k, v in delta.items()},
                )
            )
        previous = signals
    save(folder, "comparison", comparison)
    save(folder, "changes", changes)
    phases = []
    for channel in ("news", "social"):
        for clock in ("phase_at_publication", "phase_when_usable"):
            counts = defaultdict(Counter)
            for r in original:
                if (
                    r["common"] == "True"
                    and r["decision_utc"] >= "2025"
                    and (r["kind"] == "social") == (channel == "social")
                ):
                    counts[r["decision_utc"]][r[clock]] += 1
            for key, pre, during in [
                ("none_observed", False, False),
                ("pre_only", True, False),
                ("during_only", False, True),
                ("both", True, True),
            ]:
                times = [
                    t
                    for t in later
                    if bool(counts[t]["pre"]) == pre
                    and bool(counts[t]["during"]) == during
                ]
                labels = Counter(rows[t]["label"] for t in times)
                phases.append(
                    dict(
                        channel=channel,
                        clock=clock,
                        phase=key,
                        episodes=len(times),
                        **{c: labels[c] for c in CLASSES},
                        pre_messages=sum(counts[t]["pre"] for t in times),
                        during_messages=sum(counts[t]["during"] for t in times),
                    )
                )
    save(folder, "phases", phases)


def matching_episode(times, r):
    pub, seen, ready = r["published"], r["seen"], r["ready"]
    check(pub <= seen <= ready - 60, "publication clock")
    i = bisect_left(times, pub)
    if i == len(times) or pub < times[i] - 3600:
        return None, "outside"
    return times[i], "in_time" if ready <= times[i] else "too_late"


def supplement(rows, original, cache, folder):
    times = sorted(map(timestamp, rows))
    check(
        all(b - a > 3600 for a, b in itertools.pairwise(times)),
        "nonunique event assignment",
    )
    known = {
        (x["decision_utc"], canonical(x["url"]))
        for x in original
        if x["kind"] != "social"
    }
    timeline = []
    summary = []
    for archive in ("feeds", "exchange", "social"):
        items = json.loads((cache / (archive + ".json")).read_text())
        stats = Counter()
        matched = set()
        for r in items:
            t, status = matching_episode(times, r)
            stats[status] += 1
            if t is None:
                continue
            w = rows[utc(t)]
            onset = w["onset_utc"]

            def phase(v, onset=onset):
                if not onset:
                    return "unknown"
                return "pre" if v < timestamp(onset) else "during"

            same_url = (utc(t), canonical(r["url"])) in known
            accepted = status == "in_time"
            if accepted:
                matched.add(t)
                stats["same_url"] += int(same_url)
            timeline.append(
                {
                    "decision_utc": utc(t),
                    "original_common": w["common"],
                    "onset_utc": onset,
                    "source": r["source"],
                    "channel": r["channel"],
                    "published_utc": utc(r["published"]),
                    "observed_utc": utc(r["seen"]),
                    "usable_utc": utc(r["ready"]),
                    "phase_at_publication": phase(r["published"]),
                    "phase_when_usable": phase(r["ready"])
                    if accepted
                    else "after_decision",
                    "window_status": status,
                    "original_url_match": same_url,
                    "use": "audit",
                    "url": r["url"],
                    "ref": r["ref"],
                }
            )
        summary.append(
            {
                "archive": archive,
                "screened": len(items),
                "outside_windows": stats["outside"],
                "too_late": stats["too_late"],
                "in_time": stats["in_time"],
                "matching_original_url": stats["same_url"],
                "episodes_with_in_time_records": len(matched),
                "of_these_original_common": sum(
                    rows[utc(t)]["common"] == "True" for t in matched
                ),
                "verified_complete_hours": "unknown",
                "used_in_models": False,
            }
        )
    # A blank is unknown. A positive integer is a lower bound, never a full feed count.
    observed = defaultdict(Counter)
    for x in timeline:
        if x["window_status"] == "in_time":
            observed[x["decision_utc"]][x["channel"]] += 1
            if x["channel"] == "rss" and domain_of(x["url"]) in MEDIA:
                observed[x["decision_utc"]]["original_domains"] += 1
    save(
        folder,
        "episodes",
        [
            {
                "decision_utc": t,
                "onset_utc": w["onset_utc"],
                "original_news_ok": w["news_coverage"],
                "original_irc_ok": w["social_coverage"],
                "original_common": w["common"],
                "original_news": w["news_observed"]
                if w["news_coverage"] == "True"
                else None,
                "original_irc": w["social_observed"]
                if w["social_coverage"] == "True"
                else None,
                "extra_rss_min": observed[t].get("rss"),
                "rss_original_domains_min": observed[t].get("original_domains"),
                "extra_post_candidates_min": observed[t].get("social_snapshot"),
                "technical_merges_min": observed[t].get("technical_merge"),
                "btc_entry": w["btc_entry"],
                "eth_entry": w["eth_entry"],
                "btc_30m_bp": w["btc_30m_bp"],
                "eth_30m_bp": w["eth_30m_bp"],
                "basket_label": w["label"],
            }
            for t, w in rows.items()
        ],
    )
    detail = []
    for src in sorted({r["source"] for r in timeline}):
        stream = [r for r in timeline if r["source"] == src]
        good = [r for r in stream if r["window_status"] == "in_time"]
        phases = Counter(
            (r["phase_at_publication"], r["phase_when_usable"]) for r in good
        )
        detail.append(
            {
                "source": src,
                "records_in_time": len(good),
                "records_late": len(stream) - len(good),
                "pre_to_pre": phases[("pre", "pre")],
                "pre_to_during": phases[("pre", "during")],
                "during_to_during": phases[("during", "during")],
                "no_onset": phases[("unknown", "unknown")],
                "distinct_decisions": len({r["decision_utc"] for r in good}),
                "matched_urls": sum(r["original_url_match"] for r in good),
            }
        )
    save(folder, "source_matches", detail)
    save(folder, "supplement_coverage", summary)
    for event in original:
        if event["window"] != "episode":
            continue
        t = event["decision_utc"]
        scope = (
            ("train" if t < "2025" else "test")
            if event["common"] == "True"
            else "excluded"
        )
        timeline.append(
            {
                "decision_utc": t,
                "original_common": event["common"],
                "onset_utc": event["onset_utc"],
                "source": event["source"],
                "channel": "original_" + event["kind"],
                "published_utc": event["published_utc"],
                "observed_utc": event["first_seen_utc"],
                "usable_utc": event["usable_utc"],
                "phase_at_publication": event["phase_at_publication"],
                "phase_when_usable": event["phase_when_usable"],
                "window_status": "in_time",
                "original_url_match": None,
                "use": scope,
                "url": event["url"],
                "ref": event["first_message_hash"],
            }
        )
    # Prices and targets are appended only for reading the retrospective timeline.
    for event in timeline:
        ep = rows[event["decision_utc"]]
        for k in ("btc_entry", "eth_entry", "btc_30m_bp", "eth_30m_bp", "label"):
            event[k] = ep[k]
    save(
        folder,
        "timeline",
        sorted(timeline, key=lambda r: (r["decision_utc"], r["usable_utc"], r["url"])),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, default=OUT)
    p.add_argument("--cache", type=Path)
    args = p.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    windows, events, metrics = inputs()
    frozen(windows, events, metrics, args.out)
    if args.cache:
        supplement(windows, events, args.cache, args.out)
