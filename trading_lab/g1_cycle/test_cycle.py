import unittest
import numpy as np
import pandas as pd

from .market import Market, bar_inputs, event_signals, outcome, signals
from .sources import release_time
from .study import WEEK, decide, inference, valid


def fixture(n):
    p = np.full((n, 7), 100.0)
    p[:, 6] = 50.0
    return Market.from_arrays(p, np.array([], dtype="int64"), np.array([]))


class Cycle(unittest.TestCase):
    def test_exact_funding_boundary_and_costs(self):
        data = fixture(12).data
        data[5, 0] = 110
        stamps = np.array([60_000, 60_001, 300_000, 300_010])
        market = Market.from_arrays(data, stamps, np.array([0.7, 0.01, 0.02, 0.4]))
        for side in (-1, 1):
            value = outcome(market, np.array([1]), 4, np.array([side], dtype=np.int8))
            self.assertAlmostEqual(value.funding_cost[0], side * 320)
            self.assertAlmostEqual(value.gross[0], side * 1000)
            self.assertAlmostEqual(value.spread[0], 2.1)
            self.assertAlmostEqual(value.slip[0], 4.2)
            fee = 5 * ((1 + side * 0.0003) + 1.1 * (1 - side * 0.0003))
            self.assertAlmostEqual(value.net[0], side * 680 - 6.3 - fee)

    def test_no_future_features_or_same_minute_release_use(self):
        market = fixture(13_000)
        rng = np.random.default_rng(42)
        market.data[:, 3] = 100 * np.exp(
            np.cumsum(rng.normal(0, 0.001, len(market.data)))
        )
        before = bar_inputs(market)
        first = signals(before, before)
        market.data[12_000:, 3] *= 3
        after = bar_inputs(market)
        second = signals(after, after)
        pd.testing.assert_frame_equal(before.iloc[:2400], after.iloc[:2400])
        for name in first:
            np.testing.assert_array_equal(first[name][:2400], second[name][:2400])
        market.data[9, 3] = 101
        reacts, mask, _ = event_signals(
            market, np.array([5, 10, 15, 65, 70]), np.array([5])
        )
        self.assertEqual(reacts.tolist(), [0, 1, 0, 0, 0])
        self.assertEqual(mask.tolist(), [False, True, True, True, False])

    def test_release_utc_and_daylight_saving(self):
        for date, published, zone, expected in [
            ("20230201", "February 1, 2023", "EST", "19:00"),
            ("20230726", "July 26, 2023", "EDT", "18:00"),
        ]:
            page = f"Federal Reserve issues FOMC statement <p>{published}</p> For release at 2:00 p.m. {zone}".encode()
            self.assertIn(expected, release_time(f"monetary{date}a.htm", page))
            self.assertIsNone(release_time("monetary20230503a.htm", page))

    def test_window_purge_and_missing_price(self):
        m = fixture(2 * WEEK)
        t = np.array([WEEK - 1, WEEK, WEEK + 1, 2 * WEEK - 7, 2 * WEEK - 8])
        mask = valid(m, t, 5, 0, 2 * WEEK)
        self.assertEqual(mask.tolist(), [False, True, True, False, True])
        m.data[1, 0] = np.nan
        m = Market.from_arrays(m.data, np.array([], dtype="int64"), np.array([]))
        self.assertFalse(valid(m, t, 5, 0, 2 * WEEK)[1])
        self.assertTrue(valid(m, t, 5, 0, 2 * WEEK)[2])

    def test_mechanisms_direction(self):
        size = 2050
        rng = np.random.default_rng(345)
        ret = rng.normal(0, 0.001, size)
        leader = pd.DataFrame(dict(r=ret, vol=0.001, imbalance=0.0, high_volume=True))
        follower = leader.copy()
        leader.loc[size - 1, "r"] = -0.006
        follower.loc[size - 1, ["r", "imbalance"]] = [0.0, -0.7]
        found = signals(leader, follower)
        self.assertEqual(found["btc_lead"][-1], -1)
        self.assertEqual(found["absorption"][-1], 1)
        follower.loc[size - 3 :, "imbalance"] = 0.6
        follower.loc[size - 1, "r"] = 0.002
        self.assertEqual(signals(leader, follower)["persistent_flow"][-1], 1)

    def test_underpowered_kept_in_family(self):
        stats = inference(np.array([1.0, 2.0, 3.0]), np.array([0, 1, 1]), 2)
        self.assertEqual(stats["mean_bp"], 2.0)
        self.assertEqual(stats["weekly_blocks"], 2)
        windows = {
            w: dict(p=1.0, adequate_support=False)
            for w in ("development", "replication_2025", "stability_2026")
        }
        rows = [dict(windows=windows)]
        decide(rows)
        self.assertEqual(rows[0]["status"], "INCONCLUSIVE")
        self.assertEqual(windows["development"]["by_q"], 1.0)
