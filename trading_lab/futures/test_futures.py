import unittest

import numpy as np
from PIL import Image

from trading_lab.futures.chart_agent import (
    CANDLES,
    HEIGHT,
    PANEL,
    WIDTH,
    draw_panel,
    inspect_panel,
)
from trading_lab.futures.features import alignment, inputs
from trading_lab.futures.replay import metrics
from trading_lab.futures.statistics import adjust
from trading_lab.futures.study import OFFSETS, sample_masks


def fixtures():
    markets = np.broadcast_to(
        np.array([100.0, 100.1, 99.9, 100.0, 1000.0, 200.0, 500.0], np.float32),
        (5, 2880, 7),
    ).copy()
    return markets, np.zeros(markets.shape[:2])


class FuturesTests(unittest.TestCase):
    def test_incomplete_bar_and_future_perturbation(self):
        markets, _ = fixtures()
        markets[0, 100] = np.nan
        bars, masks, design = inputs(markets, 5)
        self.assertTrue(bars[0].iloc[20].isna().all())
        changed = markets.copy()
        changed[:, 2000:, :4] *= 1.1
        _, future_masks, future_design = inputs(changed, 5)
        np.testing.assert_equal(design[0][:400], future_design[0][:400])
        for family, sides in masks[0].items():
            for a, b in zip(sides, future_masks[0][family], strict=True):
                np.testing.assert_equal(a[:400], b[:400])

    def test_labels_use_next_open_and_do_not_cross_split(self):
        markets, rates = fixtures()
        markets[0, 3, 0], markets[0, 6, 0] = 50, 55
        markets[0, 5] = np.nan
        entries, exits, targets, _ = alignment(markets, rates, 3, 3)
        self.assertEqual((entries[0], exits[0]), (3, 6))
        self.assertTrue(np.isnan(targets[0, 0]))
        lo, hi = OFFSETS["validation"]
        starts = np.array([lo - 3, lo, lo + 3, hi - 3])
        self.assertEqual(
            sample_masks(starts, starts + 3)["validation"].tolist(),
            [False, False, True, False],
        )

    def test_long_short_and_funding_cash_flows(self):
        markets, rates = fixtures()
        rates[0, 11] = 0.001
        votes = np.zeros(rates.shape, np.int8)
        votes[0, 9] = 1
        args = (1, 0, 2880, 5, "2025-01-01", tuple("ABCDE"))
        long = metrics(markets, rates, votes, *args)
        short = metrics(markets, rates, -votes, *args)
        self.assertEqual((long["long_trades"], short["short_trades"]), (1, 1))
        self.assertLess(long["funding_pnl_usdt"], 0)
        self.assertGreater(short["funding_pnl_usdt"], 0)
        for out in (long, short):
            expected = (
                10_000
                - out["fees_usdt"]
                - out["slippage_usdt"]
                + out["funding_pnl_usdt"]
            )
            self.assertAlmostEqual(out["final_usdt"], expected)
            self.assertLess(out["max_gross_equity_ratio"], 1)

    def test_corrections_and_image_agent(self):
        tests = [{"p": 0.001}, {"p": 0.04}, {"p": 0.05}, {"p": 0.5}]
        adjust(tests)
        self.assertAlmostEqual(tests[0]["holm_p"], 0.004)
        self.assertAlmostEqual(tests[3]["bh_q"], 0.5)
        markets, _ = fixtures()
        markets[0, :20, 3] = 100.05
        bars, _, _ = inputs(markets[:, :CANDLES], 1)
        panel = Image.new("RGB", (WIDTH, HEIGHT), PANEL)
        self.assertTrue(draw_panel(panel, bars[0], 1, "BTCUSDT"))
        self.assertEqual(inspect_panel(panel)["up_candles"], 20)


if __name__ == "__main__":
    unittest.main()
