import unittest

from backtesting import walk_forward_report


class WalkForwardBacktestTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            {"_league": "TEST", "date": "2026-11-20", "home": "Alpha FC",
             "away": "Beta FC", "ft_home": "2", "ft_away": "0"},
            {"_league": "TEST", "date": "2026-11-24", "home": "Gamma FC",
             "away": "Alpha FC", "ft_home": "1", "ft_away": "1"},
            {"_league": "TEST", "date": "2026-11-27", "home": "Beta FC",
             "away": "Gamma FC", "ft_home": "0", "ft_away": "1"},
            {"_league": "TEST", "date": "2026-12-01", "home": "Alpha FC",
             "away": "Beta FC", "ft_home": "1", "ft_away": "0"},
        ]

    def test_backtest_is_explicitly_simulated_and_non_destructive(self):
        report = walk_forward_report(self.rows, "2026-12-01", "2026-12-01")
        self.assertEqual(report["mode"], "SIMULATION_WALK_FORWARD")
        self.assertTrue(report["is_historical_simulation"])
        self.assertTrue(report["does_not_modify_prediction_history"])
        self.assertEqual(report["matches_evaluated"], 1)
        self.assertEqual(report["matches"][0]["actual_score"], "1-0")
        self.assertIn("one_x_two_brier", report["metrics"])

    def test_date_filter_and_limit_are_respected(self):
        report = walk_forward_report(self.rows, "2026-11-20", "2026-12-01", limit=2)
        self.assertEqual(report["matches_evaluated"], 2)
        self.assertTrue(report["truncated_at_limit"])

    def test_invalid_or_reversed_dates_are_rejected(self):
        with self.assertRaises(ValueError):
            walk_forward_report(self.rows, "2026-12-02", "2026-12-01")
        with self.assertRaises(ValueError):
            walk_forward_report(self.rows, "not-a-date", "2026-12-01")

    def test_empty_period_returns_null_rates_not_fake_zeros(self):
        report = walk_forward_report(self.rows, "2027-01-01", "2027-01-05")
        self.assertEqual(report["matches_evaluated"], 0)
        self.assertIsNone(report["metrics"]["one_x_two_accuracy"])
        self.assertIsNone(report["metrics"]["one_x_two_brier"])


if __name__ == "__main__":
    unittest.main()
