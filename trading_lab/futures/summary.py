"""Render a compact GitHub report from the machine-readable output."""

import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    d = parser.parse_args().directory
    report = json.loads((d / "report.json").read_text())
    manifest = json.loads((d / "manifest.json").read_text())
    rows = report["ranked_strategies"]
    covered = all(
        v >= 0.999
        for asset in manifest["segment_coverage"].values()
        for v in asset.values()
    )
    confirmed = report["confirmed_net_hypotheses"]
    shortlist = [
        row
        for row in rows
        if row["rank"] is not None
        and row["holdout"]["max_drawdown"] <= 0.10
        and row["holdout"]["geometric_monthly_return"] >= 0.02
    ]
    qualified = [
        row
        for row in shortlist
        if row["stress"]["net_return"] > 0
        and (row["holdout"]["annualized_daily_sharpe"] or 0) >= 1.5
        and (row["holdout"]["profit_factor"] or 0) >= 1.5
    ]
    lines = [
        "# Binance USD‑M futures research",
        "",
        f"Source commit `{manifest['study_commit']}`. GitHub Actions run `{manifest['study_run']}`.",
        "",
        "Period 2023-01-01 to 2026-12-01, UTC end-exclusive. Train 2023–2024, validation 2025, holdout Jan–Nov 2026.",
        "",
        f"- {len(manifest['archive_sha256'])} official ZIPs verified by SHA-256.",
        f"- {len(rows)} paper strategy variants, including 120 directional hypotheses and 15 trained model variants.",
        f"- {report['confirmed_directional_hypotheses']} directional and {confirmed} net-expectation confirmations.",
        (
            f"- {len(shortlist)} ranked rows reached 2% geometric monthly return with drawdown at or below 10%. "
            f"{len(qualified)} also reached the preliminary Sharpe, profit-factor and positive stress thresholds."
        ),
        "",
        "## Acceptance gates",
        "",
        f"- G0 futures archive coverage {'PASS' if covered else 'FAIL'}. Spot coverage is outside this run.",
        f"- G1 net opportunity expectation {'PASS' if confirmed else 'FAIL'} under the declared statistical tests.",
        "- G2/G3 no operational approval. The holdout is chronological for these futures hypotheses, but calendar 2026 overlaps prior lab research.",
        "- G4 not run. No continuous paper runner or order-routing feature is enabled.",
        "",
        "## Data coverage",
        "",
        "| Symbol | Observed minutes | Expected | Funding events | Max funding gap (min) |",
        "|---|---:|---:|---:|---:|",
    ]
    for symbol, row in manifest["coverage"].items():
        lines.append(
            f"| {symbol} | {row['minutes']:,} | {row['expected']:,} | "
            f"{row['funding_events']:,} | {row['max_funding_gap_minutes']:,} |"
        )
    lines += [
        "",
        "## Top 15 ranked strategies",
        "",
        "| Rank | Strategy | Net holdout | Geometric monthly | Max drawdown | Profitable months | Stress | Trades |",
        "|---:|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows[:15]:
        h = row["holdout"]
        lines.append(
            f"| {row['rank'] or '—'} | {row['id']} | {h['net_return']:+.2%} | "
            f"{h['geometric_monthly_return']:+.2%} | {h['max_drawdown']:.2%} | "
            f"{h['profitable_month_fraction']:.2%} | {row['stress']['net_return']:+.2%} | {h['trades']:,} |"
        )
    lines += [
        "",
        (
            "[All results](report.json) · [all horizons](fixed_horizons.json) · "
            "[archive manifest](manifest.json) · [chart agent evidence](charts)"
        ),
        "",
    ]
    (d / "README.md").write_text("\n".join(lines))


if __name__ == "__main__":
    main()
