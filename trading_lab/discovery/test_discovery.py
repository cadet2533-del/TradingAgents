import unittest
import numpy as np
import pandas as pd
from trading_lab.g1_cycle.market import Market
from trading_lab.futures.features import bars_for
from .observations import FEATURES, inputs, paths
from .study import match_cohort


class Discovery(unittest.TestCase):
    def test_features_do_not_read_future_and_funding_waits(self):
        n = 2500
        p = np.arange(n) * 0.002 + 100
        data = np.stack(
            [
                p,
                p + 0.2,
                p - 0.2,
                p + 0.02,
                np.ones(n) * 20,
                np.ones(n) * 5,
                np.ones(n) * 8,
            ],
            axis=1,
        )
        event = np.array([60_000, 2050 * 60_000])
        m = Market.from_arrays(data, event, np.array([0.001, 0.002]))
        news = np.array([2100])
        a, _ = inputs(m, bars_for(data, 5), news)
        changed = data.copy()
        changed[2050:, :4] *= 2
        m2 = Market.from_arrays(changed, event, np.array([0.001, 0.3]))
        b, _ = inputs(m2, bars_for(changed, 5), news)
        pd.testing.assert_frame_equal(
            a.loc[a.decision <= 2050, list(FEATURES)],
            b.loc[b.decision <= 2050, list(FEATURES)],
        )
        self.assertAlmostEqual(a.loc[a.decision == 2050, "funding_bp"].iat[0], 10)
        self.assertFalse(a.news[a.decision < 2100].any())

    def test_ambiguous_path_and_previous_minute_trailing(self):
        p = np.full((150, 7), 100.0)
        p[51, 1:3] = [103, 97]
        p[52, 0] = 99
        m = Market.from_arrays(p, np.array([], dtype=int), np.array([]))
        f = pd.DataFrame(
            dict(decision=np.arange(5, 151, 5), atr=1.0, velocity5=1.0, flow5=1.0)
        )
        v = paths(m, f, np.array([9]), np.array([1]), 1)
        self.assertEqual(v["label"][0], 5)
        self.assertTrue(v["stop_first"][0])
        self.assertFalse(v["target_first"][0])
        self.assertLess(v["dynamic"][0], -100)
        self.assertAlmostEqual(v["trailing"][0], v["dynamic"][0])
        self.assertEqual(v["gross_capture"][0], -100.00000000000009)

    def test_matching_excludes_members_reuse_and_future(self):
        df = pd.DataFrame(
            {
                "symbol": ["BTC"] * 7,
                "decision": np.arange(7) * 1440,
                "high_vol": [False] * 6 + [True],
                "window": [0] * 7,
            }
        )
        m = np.array([False, True, True, False, True, False, True])
        a, b = match_cohort(df, m)
        self.assertEqual(a.tolist(), [1, 4])
        self.assertEqual(b.tolist(), [0, 3])
        self.assertTrue(np.all(b < a))
        self.assertEqual(len(set(b)), len(b))
