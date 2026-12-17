"""Tests for uclrcde_position_bias. Standard library only. Made-up data only."""

import unittest

import uclrcde_position_bias as pb


class TestWilson(unittest.TestCase):
    def test_normal_use(self):
        p, lo, hi = pb.wilson(5, 10)
        self.assertAlmostEqual(p, 0.5)
        self.assertTrue(0.0 < lo < 0.5 < hi < 1.0)

    def test_bad_input_zero_trials(self):
        self.assertEqual(pb.wilson(0, 0), (0.0, 0.0, 0.0))


class TestMcNemar(unittest.TestCase):
    def test_normal_use(self):
        r = pb.mcnemar_exact(20, 2)
        self.assertEqual(r["n_discordant"], 22)
        self.assertLess(r["p_value"], 0.05)

    def test_bad_input_no_discordant_pairs(self):
        r = pb.mcnemar_exact(0, 0)
        self.assertEqual(r["p_value"], 1.0)


class TestSampleSize(unittest.TestCase):
    def test_normal_use(self):
        self.assertGreater(pb.mcnemar_n_required(0.22, 0.02), 0)

    def test_bad_input_equal_proportions(self):
        self.assertIsNone(pb.mcnemar_n_required(0.1, 0.1))


class TestSyntheticItems(unittest.TestCase):
    def test_normal_use(self):
        items = pb.synthetic_items(5, seed=1)
        self.assertEqual(len(items), 5)
        for it in items:
            self.assertIn(it.governing_sid, it.source_map())
            self.assertIn(it.late_sid, it.source_map())
            self.assertTrue(it.iid.startswith("PB-"))

    def test_bad_input_zero_items(self):
        self.assertEqual(pb.synthetic_items(0), [])


class TestOverride(unittest.TestCase):
    def test_normal_use(self):
        items = pb.synthetic_items(10, seed=2)
        res = pb.run_override(items, pb.READERS["recency"](seed=2), repeats=3)
        self.assertEqual(res["n_trials"], 30)
        self.assertTrue(0.0 <= res["late_wins_rate"][0] <= 1.0)

    def test_bad_input_no_items(self):
        res = pb.run_override([], pb.READERS["recency"](seed=2))
        self.assertEqual(res["n_trials"], 0)


class TestPermuteControl(unittest.TestCase):
    def test_normal_use_reports_control_arm(self):
        items = pb.synthetic_items(4, seed=3)
        res = pb.run_permute(items, pb.READERS["recency"](seed=3), max_orderings=6)
        self.assertIn("flip_rate_fixed_control", res)
        self.assertIn("position_effect_pp", res)
        self.assertEqual(len(res["position_effect_ci95_pp"]), 2)

    def test_bad_input_no_items(self):
        res = pb.run_permute([], pb.READERS["recency"](seed=3))
        self.assertEqual(res["n_items"], 0)


class TestCompareArms(unittest.TestCase):
    def test_normal_use_detects_the_planted_effect(self):
        items = pb.synthetic_items(40, seed=4)
        a = pb.run_override(items, pb.READERS["recency"](seed=4), repeats=5)
        b = pb.run_override(items, pb.READERS["ledger"](seed=4), repeats=5)
        c = pb.compare_arms(a, b, "late_wins", min_useful_pp=2.0)
        self.assertEqual(c["verdict"], "IMPROVEMENT")
        self.assertGreater(c["difference_pp"], 2.0)

    def test_bad_input_identical_arms_are_inconclusive(self):
        items = pb.synthetic_items(10, seed=5)
        a = pb.run_override(items, pb.READERS["recency"](seed=5), repeats=2)
        c = pb.compare_arms(a, a, "late_wins")
        self.assertIn("INCONCLUSIVE", c["verdict"])


class TestNoModelIsCalled(unittest.TestCase):
    def test_module_imports_no_network_library(self):
        src = open(pb.__file__).read()
        for banned in ("import requests", "urllib.request", "http.client", "socket"):
            self.assertNotIn(banned, src)


if __name__ == "__main__":
    unittest.main()
