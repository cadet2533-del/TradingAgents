import unittest
import numpy as np
from trading_lab.g1_cycle.market import Market
from .episodes import classify, first_cross, leader
from .portfolio import simulate
from .statistics import summarize


class Selloff(unittest.TestCase):
    def test_labels_and_onset(self):
        p = np.full((100, 7), 100.0)
        p[9, 3] = 99.0
        self.assertEqual(first_cross(p, 30, 1.0), 10)
        self.assertEqual(leader(10, 10), "same_minute")
        self.assertEqual(leader(None, 10), "only_ETH")
        self.assertEqual(
            [classify(x) for x in (-17, -16, 16, 17)],
            ["fall", "quiet", "quiet", "bounce"],
        )
        self.assertEqual(summarize([])["n"], 0)

    def test_accounting_gap_stops_and_funding(self):
        p = np.full((100, 7), 100.0)
        m = Market.from_arrays(
            p, np.array([60000, 60001, 31 * 60000], int), np.array([0.5, 0.001, 0.001])
        )
        row = dict(t=0, utc="x", flow="buyers")
        r = simulate([m, m], [row], 0)
        self.assertAlmostEqual(r["costs_usdt"]["funding"], 6.0)
        self.assertAlmostEqual(r["net_usdt"], -10.8)
        self.assertAlmostEqual(r["max_drawdown_pct"], 0.108)
        self.assertEqual(
            simulate([m, m], [dict(row, flow="mixed")], 0)["net_usdt"], 0.0
        )
        p[4, :4] = 98.0
        m = Market.from_arrays(p, np.array([], int), np.array([]))
        r = simulate([m, m], [row], 0)
        self.assertAlmostEqual(r["gross_usdt"], -60.0)
        self.assertEqual(r["ledger"][0]["legs"][0]["reason"], "stop")
        self.assertTrue(r["max_drawdown_pct"] > 0.6)

    def test_membership_bounds_and_margin(self):
        from .bounded import membership

        rng = np.random.default_rng(74619)
        centers = rng.normal(size=(6, 4))
        x = rng.normal(size=(200, 3))
        certain, possible = membership(x, centers)
        for f in np.linspace(-5, 5, 121):
            z = np.column_stack((x, np.full(len(x), f)))
            actual = ((z[:, None, :] - centers) ** 2).sum(axis=2).argmin(axis=1) == 0
            self.assertTrue(np.all(~certain | actual))
            self.assertTrue(np.all(~actual | possible))
