import unittest

import pandas as pd

from trading_lab.replay import Portfolio
from trading_lab.research.evaluate import paired_interval
from trading_lab.research.strategies import COMPARATOR, FAMILIES, build_signals
from trading_lab.settings import INITIAL, PAIRS, TRADE_RISK


class ResearchTests(unittest.TestCase):
    def test_strategies_do_not_change_past_signals(self):
        frames = {}
        for i, pair in enumerate(PAIRS):
            close = pd.Series(100 + (j % (31 + i)) / (i + 1) for j in range(600))
            frames[pair] = pd.DataFrame(
                {
                    "close": close,
                    "high": close + 1,
                    "low": close - 1,
                    "volume": close * 3,
                }
            )
        cutoff = 420
        prefixes = {pair: frame.iloc[:cutoff] for pair, frame in frames.items()}
        for family, (_, _, grid) in FAMILIES.items():
            for params in grid:
                with self.subTest(family=family, params=params):
                    full = build_signals(family, frames, params)
                    sliced = build_signals(family, prefixes, params)
                    for pair in PAIRS:
                        for series, partial in zip(
                            full[pair], sliced[pair], strict=True
                        ):
                            pd.testing.assert_series_equal(
                                series.iloc[:cutoff], partial
                            )
        for pair in PAIRS:
            for baseline, ai in zip(
                build_signals("ema_fixed", frames, COMPARATOR)[pair],
                build_signals("ai", frames, COMPARATOR)[pair],
                strict=True,
            ):
                pd.testing.assert_series_equal(baseline, ai)

    def test_fee_and_slippage_counted_at_both_fills(self):
        book = Portfolio(fee=0.001, slippage=0.0005)
        stamp = pd.Timestamp("2025-01-01", tz="UTC")
        book.new_day(stamp, INITIAL)
        prices = dict.fromkeys(PAIRS, 100.0)
        book.buy(PAIRS[0], stamp, prices)
        pos = book.positions[PAIRS[0]]
        self.assertAlmostEqual(pos.planned_loss, INITIAL * TRADE_RISK)
        book.sell(PAIRS[0], stamp, pos.stop, "stop")
        trade = book.trades[0]
        self.assertAlmostEqual(trade["entry"], 100.05)
        self.assertAlmostEqual(trade["exit"], pos.stop * 0.9995)
        self.assertAlmostEqual(trade["pnl"], -pos.planned_loss)
        self.assertAlmostEqual(
            trade["fees"], 0.001 * trade["quantity"] * (trade["entry"] + trade["exit"])
        )

    def test_disable_uses_only_completed_trades_and_keeps_exits(self):
        book = Portfolio(disable_underperformance=True)
        stamp = pd.Timestamp("2025-01-01", tz="UTC")
        prices = dict.fromkeys(PAIRS, 100.0)
        for day in range(11):
            book.new_day(stamp + pd.Timedelta(days=day), book.cash)
            book.buy(PAIRS[0], stamp, prices)
            book.sell(PAIRS[0], stamp, 98.0, "stop")
        self.assertIsNone(book.disabled)
        book.new_day(stamp + pd.Timedelta(days=11), book.cash)
        book.buy(PAIRS[0], stamp, prices)
        book.buy(PAIRS[1], stamp, prices)
        book.sell(PAIRS[0], stamp, 98.0, "stop")
        self.assertEqual(book.disabled["closed_trades"], 12)
        book.buy(PAIRS[2], stamp, prices)
        self.assertNotIn(PAIRS[2], book.positions)
        book.sell(PAIRS[1], stamp, 100.0, "model_exit")
        self.assertEqual(len(book.trades), 13)
        self.assertFalse(book.positions)

    def test_paired_bootstrap_identical_outcomes(self):
        folds = [{"daily_returns": [0.03, -0.01, 0.0] * 4}]
        self.assertEqual(paired_interval(folds, folds), [0, 0])


if __name__ == "__main__":
    unittest.main()
