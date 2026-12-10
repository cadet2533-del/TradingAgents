import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
import numpy as np
import pandas as pd
from trading_lab.g1_cycle.market import Market
from .experiment import evaluate, labels, pairs, run, sealed, uncertainty


class Prospective(unittest.TestCase):
    def test_calendar_guard_precedes_file_and_network(self):
        with (
            patch(
                "trading_lab.confirm_patterns.experiment.datetime", wraps=datetime
            ) as clock,
            patch("trading_lab.confirm_patterns.experiment.market_data") as fetch,
        ):
            clock.now.return_value = datetime(2028, 6, 30, 23, 59, tzinfo=timezone.utc)
            with self.assertRaisesRegex(ValueError, "NOT RUN"):
                run(Path("/tmp/never-created-by-prospective-test"))
            fetch.assert_not_called()
        sealed(datetime(2028, 7, 1, tzinfo=timezone.utc))

    def test_flat_held_and_ambiguous_labels(self):
        data = np.full((130, 7), 100.0)
        data[32, 1] = 105
        data[61, 0] = 103
        data[68, 1:3] = [106, 94]
        m = Market.from_arrays(data, np.array([], dtype=int), np.array([]))
        held, quiet = labels(m, np.array([0, 31, 63]), np.array([4.0, 4.0, 4.0]))
        self.assertEqual(held.tolist(), [False, True, False])
        self.assertEqual(quiet.tolist(), [True, False, False])

    def test_random_controls_tied_to_eligibility(self):
        df = pd.DataFrame(
            dict(
                symbol=["BTCUSDT"] * 8,
                decision=np.arange(8) * 1440,
                decile=[1] * 6 + [2, 2],
                state=[2, 2, 2, 2, 0, 2, 0, 2],
                prev=[1, 0, 1, 0, 2, 0, 0, 0],
            )
        )
        mem = (df.prev == 0) & (df.state == 2)
        ref = (df.prev != 0) & (df.state == 2)
        a, b = pairs(df, mem.to_numpy(), ref.to_numpy())
        self.assertEqual(len(set(b)), len(b))
        self.assertTrue(np.all(b < a))
        self.assertTrue(ref.iloc[b].all())
        self.assertTrue((df.decile.to_numpy()[a] == df.decile.to_numpy()[b]).all())
        self.assertEqual(a.tolist(), [1, 3])
        for name in (
            "held_atr",
            "held_fixed",
            "quiet_atr",
            "quiet_fixed",
            "net",
            "stress",
        ):
            df[name] = 0.0
        rs = evaluate(df)
        self.assertEqual([r["behavior_status"] for r in rs], ["INCONCLUSIVE"] * 2)
        self.assertTrue(all(r["by_q"] == 1 for r in rs))
        self.assertEqual(uncertainty(np.array([]), np.array([]))["mean"], None)
