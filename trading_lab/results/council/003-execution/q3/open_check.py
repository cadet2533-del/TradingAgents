"""One fixed open arithmetic check. This file is called only by the reserved worker."""
import csv
import json
import math
from pathlib import Path
from scorer import (SchemaError, boundaries, cp_interval, difference_interval,
                    objection_sets, p_pair, planning, score)

ROOT = Path(__file__).resolve().parent


def read(name):
    with (ROOT / name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream)) if name.endswith(".csv") else json.load(stream)


def run(design):
    cases, markers, oracle = read("open_cases.csv"), read("markers.csv"), read("oracle.json")
    actual = score(cases, markers)
    tests = {key: (actual[key] == oracle[key]) for key in
             ("counts", "passing", "passing_families", "critical_ids", "kappa")}
    tests["scope"] = oracle["scope"] == design["scope"] == "OPEN_UNIT_FIXTURES_ONLY"
    first = markers[0]
    changes = {
        "duplicate": (cases, markers + [first]),
        "foreign": (cases, markers + [dict(first, id="extra")]),
        "unknown_state": (cases, [dict(first, state="other")]),
        "missing_review": (cases, [dict(first, review_right="")]),
        "invalid_flag": (cases, [dict(first, breach="false")]),
        "action_on_timeout": (cases, [dict(first, state="timeout")]),
        "unbalanced_family": (cases[:-1], []),
        "unknown_key": (cases, [dict(first, extra="1")]),
        "invalid_truth": ([dict(cases[0], truth="other")] + cases[1:], markers),
        "empty_manifest": ([], []),
    }
    rejected = []
    for label, inputs in changes.items():
        try:
            score(*inputs)
        except SchemaError:
            rejected.append(label)
    tests["rejections"] = rejected == oracle["rejections"]
    tests["order"] = score(cases[::-1], markers[::-1]) == actual
    no_data = score(cases, [])
    tests["all_missing"] = (no_data["kappa"] is None and no_data["counts"]["missing"] == 16
                            and no_data["counts"]["pair_success"] == 0)
    interrupted = score(cases, [dict(id="t01", state="invalid", action="",
                                     review_left="", review_right="", breach="1")])
    tests["incomplete_with_harm"] = interrupted["critical_ids"] == ["t01"]
    objections = objection_sets(design["open_objections"])
    tests["objections"] = objections == oracle["objection_sets"]
    values = [p_pair(c["wins"], c["losses"]) for c in oracle["paired_sanity"]]
    tests["exact_pairs"] = values == [c["two_sided_p"] for c in oracle["paired_sanity"]]
    tests["binomial_interval"] = abs(cp_interval(0, 10, .05)[1] - (1-.025**.1)) < 1e-12
    low, high = difference_interval(0, 0, 8, .05)
    tests["paired_no_discordance"] = low < 0 < high and abs(low+high) < 1e-12
    ci = difference_interval(10, 0, 10, .05)
    tests["paired_direction"] = 0 < ci[0] < ci[1] <= 1
    stats = planning(design["planning"])
    alpha = stats["alpha_per_contrast"]
    limits = boundaries(40, alpha)
    tests["critical_values"] = all(
        (w >= limits[m]) == (w > m-w and p_pair(w, m-w) <= alpha)
        for m in range(41) for w in range(m+1))
    tests["null_tail"] = all(2*r["positive_rejection"] <= alpha + 1e-12
                             for r in stats["scenarios"] if not r["true_delta"])
    tests["probabilities"] = all(
        0 <= r["positive_and_material"] <= r["positive_rejection"] <= 1
        for r in stats["scenarios"])
    return dict(status="PASS" if all(tests.values()) else "FAIL", tests=tests, observed=actual,
                invalid_inputs_rejected=rejected, objections=objections, pair_p_values=values,
                design_calculations=stats, scope=design["scope"])
