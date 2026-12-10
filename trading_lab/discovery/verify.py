"""Check every cohort and the sealed discovery inputs, including empty strata."""

import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
from .observations import LABELS, WINDOWS
from .study import DESIGN, METRICS
from trading_lab.g1_cycle.market import PRIOR, INVENTORY


def verify(folder):
    def read(name):
        return json.loads((folder / f"{name}.json").read_text())

    m = read("manifest")
    cat = read("catalog")
    waves = read("waves")
    profiles = read("outcome_profiles")
    states = read("states")
    g0 = json.loads(PRIOR.read_text())["archive_sha256"]
    for key, file in [
        ("design_sha256", DESIGN),
        ("g0_sha256", PRIOR),
        ("news_sha256", INVENTORY),
    ]:
        assert hashlib.sha256(file.read_bytes()).hexdigest() == m[key]
    assert all(
        len(s["sha256"]) == 94 and all(g0[p] == v for p, v in s["sha256"].items())
        for s in m["sources"].values()
    )
    assert len(cat) == 47
    assert (
        sum(cat[f"state_{i}"]["observed"] for i in range(6))
        == m["eligible"]
        == sum(sum(v.values()) for v in m["eligible_by_asset_window"].values())
    )
    assert len(states["centroids_z"]) == 6
    assert cat["fomc"]["distinct_release_times"] <= 31
    n = 0
    for c in cat.values():
        assert (
            c["matched"] + c["unmatched"]
            == c["observed"]
            == sum(c["all_outcome_counts"].values())
        )
        assert (
            c["matched"]
            == sum(c["matched_event_counts"].values())
            == sum(c["matched_control_counts"].values())
        )
        for k in ("window", "symbol", "high_vol"):
            assert sum(t["n"] for t in c["stability"][k].values()) == c["matched"]
        for k in METRICS:
            r = c["effects"][k]
            if c["matched"]:
                np.testing.assert_allclose(
                    r["event"] - r["control"], r["difference"], atol=1e-10
                )
                if k in ("held_up", "held_down", "no_breach"):
                    np.testing.assert_allclose(
                        r["event"], c["matched_event_counts"][k] / c["matched"]
                    )
                    np.testing.assert_allclose(
                        r["control"], c["matched_control_counts"][k] / c["matched"]
                    )
                if r["ci95"]:
                    assert r["ci95"][0] <= r["ci95"][1]
                n += 1
    for sym in profiles:
        for w in WINDOWS:
            assert (
                sum(profiles[sym][w][k]["n"] for k in LABELS)
                == m["eligible_by_asset_window"][sym][w]
            )
            v = waves[sym][w]
            assert (
                v["all"]["n"]
                == v["up"]["n"] + v["down"]["n"]
                == v["high_vol"]["n"] + v["low_vol"]["n"]
            )
            assert v["all"]["confirmation_delay_min_q05_50_95"][0] >= 5
    print(
        f"Verified {len(cat)} cohorts, {n} matched contrasts and {m['eligible']} observations."
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    verify(p.parse_args().folder)
