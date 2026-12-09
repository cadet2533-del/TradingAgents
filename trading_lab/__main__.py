"""Run a local historical simulation or serve its read-only monitoring UI."""

import argparse
import json
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from trading_lab.settings import (
    DAY_LIMIT,
    DRAWDOWN_LIMIT,
    FEE,
    INITIAL,
    PAIRS,
    STOP,
    TRADE_RISK,
)

DEFAULT_RUNS = Path(__file__).parent / "runs"


def backtest(args):
    import pandas as pd

    from trading_lab.data import REVISION, atomic_write, load_candles
    from trading_lab.freqtrade_run import run_freqtrade
    from trading_lab.replay import replay

    start, end = [pd.Timestamp(day, tz="UTC") for day in (args.start, args.end)]
    if not date(2025, 1, 1) <= args.start < args.end <= date(2026, 12, 9):
        raise SystemExit(
            "Use a nonempty interval within 2025-01-01 to 2026-12-09 (end exclusive)."
        )
    output = args.output.resolve()
    frames, sources = load_candles(output / "cache", start, end)
    with TemporaryDirectory(prefix="freqtrade-", dir=output) as temp:
        baseline = run_freqtrade(frames, start, end, Path(temp))
    portfolio = replay(frames, start, end)
    report = {
        "mode": "historical_replay",
        "start": args.start.isoformat(),
        "end_exclusive": args.end.isoformat(),
        "pairs": PAIRS,
        "timeframe": "1h",
        "source": {
            "name": "Binance Spot via static-klines",
            "revision": REVISION,
            "sha256": sources,
        },
        "model": "deterministic local trend score (test stub)",
        "limits": {
            "initial_equity": INITIAL,
            "risk_per_trade": TRADE_RISK,
            "daily_loss": DAY_LIMIT,
            "max_drawdown": DRAWDOWN_LIMIT,
            "stop": STOP,
            "fee_per_side": FEE,
            "leverage": 1,
        },
        "freqtrade": baseline,
        "portfolio": portfolio,
    }
    target = output / "report.json"
    atomic_write(
        target,
        json.dumps(report, allow_nan=False, default=lambda obj: obj.item()).encode(),
    )
    print(
        f"Portfolio: {len(portfolio['trades'])} trades, {portfolio['final_equity']:,.2f} USDT"
    )
    print(f"Report: {target}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser(
        "backtest", help="Download public candles and run both historical engines"
    )
    run.add_argument("--start", default=date(2025, 1, 1), type=date.fromisoformat)
    run.add_argument(
        "--end",
        default=date(2026, 1, 1),
        type=date.fromisoformat,
        help="Exclusive UTC date",
    )
    run.add_argument("--output", default=DEFAULT_RUNS, type=Path)
    ui = commands.add_parser("serve", help="Serve the report locally")
    ui.add_argument("--port", type=int, default=3000)
    ui.add_argument("--host", default="127.0.0.1")
    ui.add_argument("--report", default=DEFAULT_RUNS / "report.json", type=Path)
    args = parser.parse_args()
    if args.command == "backtest":
        backtest(args)
    else:
        from trading_lab.monitor import serve

        serve(args.host, args.port, args.report.resolve())


if __name__ == "__main__":
    main()
