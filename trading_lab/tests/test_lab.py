import json
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pandas as pd
from freqtrade.enums import RunMode

from trading_lab.monitor import handler_for
from trading_lab.replay import Portfolio, replay
from trading_lab.settings import (
    DAY_LIMIT,
    DRAWDOWN_LIMIT,
    FEE,
    INITIAL,
    PAIRS,
    TRADE_RISK,
)
from trading_lab.signals import signals
from trading_lab.strategies.LabStrategy import LabStrategy


class RiskTests(unittest.TestCase):
    def setUp(self):
        self.stamp = pd.Timestamp("2025-01-01", tz="UTC")
        self.price = dict.fromkeys(PAIRS, 100.0)
        self.book = Portfolio()
        self.book.new_day(self.stamp, INITIAL)

    def test_roundtrip_stop_budget_and_cash(self):
        for pair in PAIRS:
            self.book.buy(pair, self.stamp, self.price)
        self.assertGreaterEqual(self.book.cash, 0)
        self.assertLessEqual(
            sum(pos.cost for pos in self.book.positions.values()), INITIAL
        )
        self.assertEqual(len(self.book.positions), 3)
        first = self.book.positions[PAIRS[0]]
        self.assertAlmostEqual(first.planned_loss, INITIAL * TRADE_RISK)
        for pos in self.book.positions.values():
            self.assertLessEqual(
                pos.planned_loss, pos.entry_equity * TRADE_RISK + 1e-10
            )
            self.assertAlmostEqual(pos.planned_loss, pos.cost - pos.proceeds(pos.stop))
        self.book.stress_candle(self.stamp, self.price, dict.fromkeys(PAIRS, 90.0))
        self.assertEqual(len(self.book.trades), 3)
        for trade in self.book.trades:
            self.assertEqual(trade["reason"], "stop")
            self.assertAlmostEqual(trade["pnl"], -trade["planned_loss"])
            gross = trade["quantity"] * (trade["exit"] - trade["entry"])
            self.assertAlmostEqual(trade["fees"], gross - trade["pnl"])
            self.assertAlmostEqual(trade["fees"], trade["quantity"] * 198 * FEE)

    def test_daily_boundary_flattens_and_resets_at_utc_midnight(self):
        self.book.buy(PAIRS[0], self.stamp, self.price)
        # Today's risk budget is nearly exhausted by losses earlier in the day.
        self.book.cash -= 180
        self.book.stress_candle(self.stamp, self.price, dict.fromkeys(PAIRS, 98.1))
        self.assertEqual(len(self.book.trades), 1)
        self.assertEqual(self.book.trades[0]["reason"], "daily_limit")
        self.assertAlmostEqual(self.book.cash, INITIAL * (1 - DAY_LIMIT))
        self.assertGreater(self.book.trades[0]["exit"], 98.0)
        self.book.buy(PAIRS[1], self.stamp, self.price)
        self.assertFalse(self.book.positions)
        self.book.new_day(self.stamp + pd.Timedelta(days=1), self.book.cash)
        self.book.buy(PAIRS[1], self.stamp, self.price)
        self.assertIn(PAIRS[1], self.book.positions)

    def test_drawdown_latch_persists_after_day_reset(self):
        self.book.peak = 11000
        self.book.cash = self.book.peak * (1 - DRAWDOWN_LIMIT)
        self.book.check_limits(self.stamp, self.price)
        self.assertTrue(self.book.halted)
        self.assertEqual(self.book.events[0]["reason"], "max_drawdown")
        self.book.new_day(self.stamp + pd.Timedelta(days=1), self.book.cash)
        self.book.buy(PAIRS[0], self.stamp, self.price)
        self.assertFalse(self.book.positions)

    def test_existing_stop_budget_is_reserved(self):
        self.book.cash = 9850
        self.book.buy(PAIRS[0], self.stamp, self.price)
        self.book.buy(PAIRS[1], self.stamp, self.price)
        self.assertAlmostEqual(self.book.positions[PAIRS[0]].planned_loss, 49.25)
        self.assertLess(self.book.positions[PAIRS[1]].planned_loss, 1)
        self.book.buy(PAIRS[2], self.stamp, self.price)
        self.assertNotIn(PAIRS[2], self.book.positions)

    def test_gap_fills_at_open_and_records_breach(self):
        index = pd.date_range(self.stamp, periods=4, freq="h")
        frames = {
            pair: pd.DataFrame(
                {
                    "date": index,
                    "open": [100, 100, 60, 60],
                    "high": [100, 100, 62, 62],
                    "low": [100, 100, 59, 59],
                    "close": [100, 100, 61, 61],
                    "volume": 1,
                }
            )
            for pair in PAIRS
        }

        def synthetic_signal(frame):
            return pd.Series([True, True, True, True]), pd.Series(
                False, index=frame.index
            )

        with patch("trading_lab.replay.signals", side_effect=synthetic_signal):
            report = replay(frames, index[0], index[-1] + pd.Timedelta(hours=1))
        self.assertEqual(len(report["trades"]), 3)
        self.assertEqual({trade["reason"] for trade in report["trades"]}, {"gap_stop"})
        self.assertTrue(
            all(trade["opened"] == index[1].isoformat() for trade in report["trades"])
        )
        self.assertTrue(all(trade["exit"] == 60 for trade in report["trades"]))
        self.assertGreater(report["max_drawdown"], DRAWDOWN_LIMIT)
        self.assertGreater(report["worst_day"], DAY_LIMIT)
        self.assertTrue(report["equity_curve"][-1]["drawdown_lock"])
        self.assertAlmostEqual(
            report["total_fees"], sum(t["fees"] for t in report["trades"])
        )

    def test_signal_is_prefix_invariant(self):
        frame = pd.DataFrame({"close": [100 + i / 4 for i in range(75)], "volume": 1})
        original = signals(frame)
        prefix = signals(frame.iloc[:60])
        for complete, truncated in zip(original, prefix, strict=True):
            pd.testing.assert_series_equal(complete.iloc[:60], truncated)

    def test_strategy_rejects_live_and_nonspot_modes(self):
        for mode, dry, market in [
            (RunMode.LIVE, False, "spot"),
            (RunMode.DRY_RUN, True, "spot"),
            (RunMode.BACKTEST, True, "futures"),
        ]:
            with self.assertRaisesRegex(ValueError, "offline spot backtests"):
                LabStrategy({"runmode": mode, "dry_run": dry, "trading_mode": market})


class MonitorTests(unittest.TestCase):
    def test_monitor_serves_only_assets_and_report(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "report.json"
            with ThreadingHTTPServer(("127.0.0.1", 0), handler_for(path)) as server:
                thread = Thread(target=server.serve_forever)
                thread.start()
                base = f"http://127.0.0.1:{server.server_port}"
                try:
                    with self.assertRaises(HTTPError) as missing:
                        urlopen(base + "/api/report")
                    self.assertEqual(missing.exception.code, 404)
                    missing.exception.close()
                    path.write_text('{"mode":"historical_replay"}')
                    with urlopen(base + "/api/report") as response:
                        self.assertEqual(
                            json.load(response)["mode"], "historical_replay"
                        )
                    with urlopen(base) as response:
                        self.assertIn(b"AI Trading Lab", response.read())
                    with patch("sys.stderr") as stderr:
                        stderr.write.side_effect = BrokenPipeError
                        with urlopen(base + "/api/report", timeout=2) as response:
                            self.assertEqual(response.status, 200)
                    for body in ("{broken", "[]"):
                        path.write_text(body)
                        with self.assertRaises(HTTPError) as malformed:
                            urlopen(base + "/api/report")
                        with malformed.exception as response:
                            self.assertEqual(response.code, 422)
                            self.assertIn("повреждён", json.load(response)["error"])
                    path.unlink()
                    path.mkdir()
                    with self.assertRaises(HTTPError) as unreadable:
                        urlopen(base + "/api/report")
                    with unreadable.exception as response:
                        self.assertEqual(response.code, 503)
                        self.assertIn("прочитать", json.load(response)["error"])
                    for route, status, method in [
                        ("/../.git/config", 404, "GET"),
                        ("/api/report", 501, "POST"),
                    ]:
                        with self.assertRaises(HTTPError) as denied:
                            urlopen(Request(base + route, method=method))
                        self.assertEqual(denied.exception.code, status)
                        denied.exception.close()
                finally:
                    server.shutdown()
                    thread.join()


if __name__ == "__main__":
    unittest.main()
