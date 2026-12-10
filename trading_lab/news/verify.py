"""Verify published inputs, same-episode scores, and portfolio cash reconciliation offline."""

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from trading_lab.selloff.episodes import CLASSES
from .archive import EP, timestamp
from .compare import VARIANTS, decide, paired


def verify(folder):
    report = json.loads((folder / "report.json").read_text())

    def rows(name):
        with (folder / f"{name}.csv").open(newline="") as file:
            return list(csv.DictReader(file))

    for name, sha in report["archive_sha256"].items():
        assert (
            hashlib.sha256((folder / "archive" / name).read_bytes()).hexdigest() == sha
        )
    assert hashlib.sha256(EP.read_bytes()).hexdigest() == report["episodes_sha256"]
    episodes = {r["utc"]: r for r in map(json.loads, EP.read_text().splitlines())}
    coverage = rows("coverage")
    assert len(episodes) == 1784
    assert {r["decision_utc"] for r in coverage if r["type"] == "episode"} == set(
        episodes
    )
    common = {r["decision_utc"]: r for r in coverage if r["common"] == "True"}
    assert all(
        r["news_coverage"] == r["social_coverage"] == r["complete_price_path"] == "True"
        for r in common.values()
    )
    expected = sorted(t for t in common if t >= "2025")
    model = report["model"]
    assert (model["train"], model["test"]) == (
        len(common) - len(expected),
        len(expected),
    )
    keys = set()
    for r in rows("chronology"):
        t = r["decision_utc"]
        assert (
            timestamp(r["published_utc"])
            <= timestamp(r["first_seen_utc"])
            <= timestamp(r["usable_utc"])
            <= timestamp(t)
        )
        assert (r["common"] == "True") <= (t in common)
        assert (t, r["url"]) not in keys
        keys.add((t, r["url"]))
        if r["onset_utc"]:
            for k, clock in [
                ("phase_at_publication", "published_utc"),
                ("phase_when_usable", "usable_utc"),
            ]:
                assert r[k] == (
                    "pre"
                    if timestamp(r[clock]) < timestamp(r["onset_utc"])
                    else "during"
                )
    control = rows("publication_controls")
    assert len({r["url"] for r in control}) == len(control)
    assert Counter(r["label"] for r in control) == report["control_outcomes"]
    pred = defaultdict(list)
    for r in rows("predictions"):
        pred[r["variant"]].append(r)
    losses = {}
    for variant, v in model["variants"].items():
        p = pred[variant]
        assert [r["utc"] for r in p] == expected
        prob = np.array([[float(r["p_" + name]) for name in CLASSES] for r in p])
        classes = np.array([CLASSES.index(episodes[t]["label"]) for t in expected])
        assert all(r["label"] == episodes[r["utc"]]["label"] for r in p)
        np.testing.assert_allclose(prob.sum(axis=1), 1.0)
        assert all(
            decide(scores) == r["signal"] for scores, r in zip(prob, p, strict=True)
        )
        losses[variant] = ((prob - np.eye(3)[classes]) ** 2).sum(axis=1)
        np.testing.assert_allclose(losses[variant].mean(), v["brier"])
        np.testing.assert_allclose(
            -np.log(prob[np.arange(len(prob)), classes]).mean(), v["log_loss"]
        )
        np.testing.assert_allclose(
            (prob.argmax(axis=1) == classes).mean(), v["accuracy"]
        )
        for mode in ("base", "stress"):
            book = v[mode]
            assert {r["utc"] for r in book["ledger"]} <= {
                r["utc"] for r in p if r["signal"] != "mixed"
            }
            assert len(book["ledger"]) == book["baskets"]
            np.testing.assert_allclose(
                book["net_usdt"], sum(r["pnl"] for r in book["ledger"])
            )
            np.testing.assert_allclose(
                book["net_usdt"], book["gross_usdt"] - sum(book["costs_usdt"].values())
            )
            np.testing.assert_allclose(
                book["final"], book["initial"] + book["net_usdt"]
            )
    for before, after in zip(VARIANTS, VARIANTS[1:]):
        if model["variants"]:
            weeks = np.array([(timestamp(t) // 86400 + 3) // 7 for t in expected])
            measured = paired(losses[before], losses[after], weeks)
            observed = model["contrasts"][after + "_vs_" + before]
            for k in ("improvement", "ci95", "p"):
                np.testing.assert_allclose(measured[k], observed[k])
    print(
        f"Verified {len(episodes)} episode rows, {len(expected)} later common episodes, {len(keys)} timeline rows and {len(control)} publication controls."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    verify(parser.parse_args().folder)
