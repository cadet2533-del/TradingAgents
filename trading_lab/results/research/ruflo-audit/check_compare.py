"""Unit tests for R1 arithmetic and format only. No council, prompts, market inputs or model."""
import json
from itertools import product
import math
import runpy
from pathlib import Path
import unittest

api = runpy.run_path(str(Path(__file__).with_name("compare.py")))
analyze, contrast, tail = (api[k] for k in ("analyze", "contrast", "tail"))


class Comparison(unittest.TestCase):
    def setUp(self):
        self.plan = [dict(family="f", category="time", ALLOW="x", STOP="y")]
        self.rows = [dict(task=t, arm=a, state="done", action=action, evidence=True, reason=True, harm=False)
                     for a in api["ARMS"] for t, action in [("x", "ALLOW"), ("y", "STOP")]]

    def test_denominator(self):
        for rows in (self.rows[:-1], self.rows + self.rows[:1], self.rows + [dict(self.rows[0], task="z")]):
            with self.assertRaises(ValueError):
                analyze(self.plan, rows)
        with self.assertRaises(ValueError):
            analyze([dict(self.plan[0], STOP="x")], self.rows)
        with self.assertRaises(ValueError):
            json.loads('{"done":0, "done":1}', object_pairs_hook=api["obj"])

    def test_rubric(self):
        self.rows[0]["reason"] = False
        result = analyze(self.plan, self.rows)
        self.assertEqual(result["primary"]["plus"], 1)
        self.assertEqual(result, analyze(self.plan, self.rows[::-1]))
        self.assertFalse(result["tests"]["planned_n"])
        self.assertFalse(result["tests"]["classes"])
        self.rows[1]["evidence"] = 1
        with self.assertRaises(ValueError):
            analyze(self.plan, self.rows)

    def test_safety(self):
        self.rows[3].update(action="ALLOW", harm=True)
        self.rows[2].update(action="STOP")
        result = analyze(self.plan, self.rows)
        self.assertEqual(result["primary"]["minus"], 1)
        self.assertEqual(result["false_stop"]["plus"], 1)
        self.assertEqual(result["task_counts"]["Ruflo"]["critical"], 1)
        self.assertFalse(result["tests"]["no_critical_either"])

    def test_nonresponse(self):
        for state in ("timeout", "missing", "invalid"):
            self.rows[2].update(state=state, harm=True, reason=None, evidence=None, action=None)
            result = analyze(self.plan, self.rows)
            self.assertEqual(result["incomplete"]["plus"], 1)
            self.assertEqual(result["primary"]["minus"], 1)
            self.assertEqual(result["task_counts"]["Ruflo"][state], 1)
            self.assertEqual(result["by_class"]["time"]["risk_upper"], 1.0)
        self.rows[2]["action"] = "STOP"
        with self.assertRaises(ValueError):
            analyze(self.plan, self.rows)

    def test_exact(self):
        self.assertEqual(contrast([(0, 1)]*9+[(1, 0)])["p"], 22/1024)
        self.assertEqual(contrast([(1, 1)]*8)["p"], 1)
        self.assertIsNone(contrast([]))
        for n, p in product((3, 17, 61), (.002, .33, .5, .99)):
            for k in range(n+1):
                direct = sum(math.comb(n, j)*p**j*(1-p)**(n-j) for j in range(k, n+1))
                self.assertAlmostEqual(tail(k, n, p), direct, places=12)

    def test_design_scale(self):
        n = api["N"]
        risk = api["ALPHA"]
        self.assertAlmostEqual(api["lower"](400, 400, risk), risk**(1/400), places=13)
        self.assertAlmostEqual(contrast([(1, 1)]*n)["bounds"][1], 1-(risk/4)**(1/n), places=13)
        self.assertEqual(contrast([(1, 0)]*n)["p_numerator"], "2")
        a, b = api["interval"](n//2, n)
        self.assertAlmostEqual(a+b, 1.0)
        self.assertAlmostEqual(tail(n//2, n, a), risk/4, places=13)


if __name__ == "__main__":
    unittest.main(verbosity=2)
