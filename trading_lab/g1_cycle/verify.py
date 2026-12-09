"""Reconcile every result, plus an independent FOMC calculation directly from source CSVs."""

import argparse
import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from trading_lab.futures.archive import CACHE, paths, read_archive
from .study import HORIZONS, INVENTORY, PRIOR, PROTOCOL, WINDOWS, digest


def same(a, b):
    if not np.isclose(a, b, rtol=1e-8, atol=1e-7):
        raise ValueError(f"Accounting mismatch: {a} versus {b}")


def raw_macro(rows):
    @lru_cache(maxsize=3)
    def raw(symbol, month):
        candle, fund = paths(symbol, pd.Timestamp(month))
        c = read_archive(CACHE / candle, [0, 1, 4])
        f = read_archive(CACHE / fund, [0, 2])
        return pd.DataFrame(
            c[:, 1:], index=c[:, 0].astype("int64"), columns=["open", "close"]
        ), f

    timestamps = [
        pd.Timestamp(r["official_release_utc"])
        for r in json.loads(INVENTORY.read_text())["fed_pages"]
        if "official_release_utc" in r
    ]
    reconciled = 0
    for row in rows:
        if row["mechanism"] != "fomc_reaction":
            continue
        for window, (start, end) in WINDOWS.items():
            gross, net, stressed = [], [], []
            for stamp in timestamps:
                decision = stamp + pd.Timedelta(minutes=5)
                if decision - pd.Timedelta(days=7) < pd.Timestamp(
                    start, tz="UTC"
                ) or decision + pd.Timedelta(
                    minutes=2 + row["horizon_min"]
                ) >= pd.Timestamp(end, tz="UTC"):
                    continue
                t = int(stamp.timestamp() * 1000)
                c, funds = raw(row["symbol"], stamp.strftime("%Y-%m-01"))
                side = np.sign(c.loc[t + 240000, "close"] - c.loc[t, "open"])
                if not side:
                    continue
                for delay, mult, result in [(1, 1, net), (2, 2, stressed)]:
                    enter = t + (5 + delay) * 60000
                    leave = enter + row["horizon_min"] * 60000
                    x, y = c.loc[enter, "open"], c.loc[leave, "open"]
                    inside = funds[(funds[:, 0] > enter) & (funds[:, 0] <= leave)]
                    funding = sum(
                        rate * c.loc[int(tm // 60000) * 60000, "open"]
                        for tm, rate in inside
                    )
                    entry_fill = x * (1 + side * 0.0003 * mult)
                    exit_fill = y * (1 - side * 0.0003 * mult)
                    result.append(
                        (
                            side * (exit_fill - entry_fill - funding)
                            - 0.0005 * mult * (entry_fill + exit_fill)
                        )
                        / x
                        * 10000
                    )
                    if delay == 1:
                        gross.append(side * (y - x) / x * 10000)
            observed = row["windows"][window]
            assert len(gross) == observed["events"]
            if gross:
                same(np.mean(gross), observed["underlying_trade"]["gross_bp"])
                same(np.mean(net), observed["net"]["mean_bp"])
                same(np.mean(stressed), observed["stress_net_bp"])
            reconciled += 1
    return reconciled


def verify(folder, with_archives=False):
    report = json.loads((folder / "report.json").read_text())
    manifest = json.loads((folder / "manifest.json").read_text())
    rows = report["primary"]
    prior = json.loads(PRIOR.read_text())["archive_sha256"]
    assert (
        manifest["protocol_sha256"] == digest(PROTOCOL)
        and manifest["release_inventory_sha256"] == digest(INVENTORY)
        and manifest["g0_manifest_sha256"] == digest(PRIOR)
    )
    assert (
        len({(r["mechanism"], r["symbol"], r["horizon_min"]) for r in rows})
        == len(rows)
        == 45
    )
    assert set(r["horizon_min"] for r in rows) == set(HORIZONS)
    for market in manifest["markets"].values():
        assert len(market["sha256"]) == 94 and all(
            h == prior[p] for p, h in market["sha256"].items()
        )
        assert len(market["coverage"]) == 47 and all(
            m["minutes"] / m["expected"] >= 0.999 for m in market["coverage"]
        )
    for row in rows + report["sol"]:
        for w in row["windows"].values():
            assert (
                w["events"]
                == sum(d["events"] for d in w["direction"].values())
                == sum(m["events"] for m in w["months"].values())
            )
            assert 0 <= w["p"] <= w["by_q"] + 1e-12 and w["by_q"] <= 1
            if not w["events"]:
                continue
            u = w["underlying_trade"]
            same(u["up"] + u["down"] + u["flat"], 1)
            same(
                u["net_bp"],
                u["gross_bp"]
                - u["funding_cost_bp"]
                - u["commission_bp"]
                - u["half_spreads_paid_bp"]
                - u["slippage_bp"],
            )
            same(u["breakeven_roundtrip_cost_bp"], u["gross_bp"] - u["funding_cost_bp"])
            if row["mechanism"] == "fomc_filter":
                f = w["filter_comparison"]
                same(-u["net_bp"], w["net"]["mean_bp"])
                same(
                    f["with_filter_bp_per_original"] - f["baseline_bp_per_original"],
                    f["lift_bp_per_original"],
                )
                same(
                    f["lift_bp_per_original"] * w["original_decisions"],
                    f["lift_bp_per_skipped"] * w["events"],
                )
            else:
                same(u["net_bp"], w["net"]["mean_bp"])
                same(u["net_bp"] - u["matched_net_bp"], w["incremental"]["mean_bp"])
        rep = [row["windows"][w] for w in list(WINDOWS)[1:]]
        supported = all(r["adequate_support"] for r in rep)
        positive = supported and all(
            r["by_q"] <= 0.05
            and r["stress_net_bp"] > 0
            and min(r["net"]["ci95_bp"][0], r["incremental"]["ci95_bp"][0]) > 0
            for r in rep
        )
        assert row["status"] == (
            "PASS" if positive else "FAIL" if supported else "INCONCLUSIVE"
        )
    assert bool(report["sol"]) == any(r["status"] == "PASS" for r in rows)
    print(f"Reconciled {len(rows)} primary trials across {len(WINDOWS)} windows.")
    if with_archives:
        n = raw_macro(rows)
        assert n == 30
        (folder / "audit.json").write_text(
            json.dumps(
                dict(
                    primary_windows=len(rows) * len(WINDOWS),
                    independent_fomc_windows=n,
                    source_code_commit=manifest["commit"],
                    method="Direct timestamp lookup in official monthly CSVs and independent signed cash-flow calculation at both latencies.",
                ),
                indent=2,
            )
            + "\n"
        )
        print(
            f"Reconstructed actual gross and net results for {n} FOMC windows directly from CSVs."
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--with-archives", action="store_true")
    args = parser.parse_args()
    verify(args.folder, args.with_archives)
