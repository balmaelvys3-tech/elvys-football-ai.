import math
import unittest
from unittest.mock import patch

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

    def test_date_filter_and_limit_report_true_available_count(self):
        report = walk_forward_report(self.rows, "2026-11-20", "2026-12-01", limit=2)
        self.assertEqual(report["matches_evaluated"], 2)
        self.assertEqual(report["matches_available_in_period"], 4)
        self.assertTrue(report["truncated_at_limit"])

    def test_missing_exact_score_probability_is_penalized_not_dropped(self):
        rows = [{
            "_league": "TEST", "date": "2026-12-01", "home": "Alpha FC",
            "away": "Beta FC", "ft_home": "10", "ft_away": "9",
        }]
        mocked_prediction = {
            "top_scores": [{"score": "0-0"}],
            "distribution": [{"score": "0-0", "probability": 100.0}],
            "outcomes": {"home_win": 40.0, "draw": 30.0, "away_win": 30.0},
        }
        with patch("backtesting.make_prediction", return_value=mocked_prediction):
            report = walk_forward_report(rows, "2026-12-01", "2026-12-01")
        self.assertEqual(report["metrics"]["score_probability_samples"], 1)
        self.assertEqual(report["metrics"]["score_probability_missing"], 1)
        self.assertTrue(math.isfinite(report["metrics"]["exact_score_log_loss"]))
        self.assertGreater(report["metrics"]["exact_score_log_loss"], 10)
        self.assertTrue(math.isfinite(report["metrics"]["one_x_two_log_loss"]))
        self.assertGreater(report["metrics"]["one_x_two_log_loss"], 10)

    def test_invalid_or_reversed_dates_are_rejected(self):
        with self.assertRaises(ValueError):
            walk_forward_report(self.rows, "2026-12-02", "2026-12-01")
        with self.assertRaises(ValueError):
            walk_forward_report(self.rows, "not-a-date", "2026-12-01")

    def test_empty_period_returns_null_rates_not_fake_zeros(self):
        report = walk_forward_report(self.rows, "2027-01-01", "2027-01-05")
        self.assertEqual(report["matches_evaluated"], 0)
        self.assertEqual(report["matches_available_in_period"], 0)
        self.assertIsNone(report["metrics"]["one_x_two_accuracy"])
        self.assertIsNone(report["metrics"]["one_x_two_brier"])
        self.assertIsNone(report["metrics"]["one_x_two_log_loss"])
        self.assertIsNone(report["metrics"]["exact_score_log_loss"])


    def test_comparison_uses_same_fixture_and_pre_match_baseline(self):
        current_distribution = [{
            "score": "1-0", "home_goals": 1, "away_goals": 0, "probability": 100.0
        }]
        baseline_distribution = [{
            "score": "0-0", "home_goals": 0, "away_goals": 0, "probability": 100.0
        }]
        with (
            patch("backtesting.make_prediction", return_value={"distribution": current_distribution}) as model,
            patch("backtesting.league_baseline", return_value=(1.1, 0.9, 12)) as baseline,
            patch("backtesting.score_distribution", return_value=baseline_distribution) as poisson,
        ):
            report = walk_forward_report(self.rows, "2026-12-01", "2026-12-01")

        model.assert_called_once_with(self.rows, "Alpha FC", "Beta FC", "2026-12-01", "TEST")
        baseline.assert_called_once_with(self.rows, "TEST", "2026-12-01")
        poisson.assert_called_once_with(1.1, 0.9)
        metrics = report["metrics"]
        self.assertEqual(metrics["current_model"]["matches"], 1)
        self.assertEqual(metrics["league_average_baseline"]["matches"], 1)
        self.assertEqual(metrics["comparison"]["exact_top1_delta_percentage_points"], 100.0)
        self.assertEqual(metrics["comparison"]["one_x_two_brier_delta_current_minus_baseline"], -2.0)
        self.assertLess(metrics["comparison"]["one_x_two_log_loss_delta_current_minus_baseline"], 0)

    def test_league_baseline_excludes_same_day_and_future_results(self):
        from app import league_baseline

        rows = [
            {"_league": "TEST", "date": "2026-11-20", "ft_home": "2", "ft_away": "0"},
            {"_league": "TEST", "date": "2026-12-01", "ft_home": "9", "ft_away": "0"},
            {"_league": "TEST", "date": "2026-12-02", "ft_home": "0", "ft_away": "8"},
            {"_league": "OTHER", "date": "2026-11-19", "ft_home": "7", "ft_away": "7"},
        ]
        home_avg, away_avg, sample = league_baseline(rows, "TEST", "2026-12-01")
        self.assertEqual(sample, 1)
        self.assertAlmostEqual(home_avg, 1.51875, places=7)
        self.assertAlmostEqual(away_avg, 1.00625, places=7)


    def test_offset_paginates_without_overlap_and_reports_next_offset(self):
        first = walk_forward_report(self.rows, "2026-11-20", "2026-12-01", limit=2, offset=0)
        second = walk_forward_report(self.rows, "2026-11-20", "2026-12-01", limit=2, offset=2)
        self.assertEqual(first["matches_evaluated"], 2)
        self.assertEqual(first["next_offset"], 2)
        self.assertTrue(first["has_more"])
        self.assertEqual(second["matches_evaluated"], 2)
        self.assertIsNone(second["next_offset"])
        first_ids = {(x["date"], x["home"], x["away"]) for x in first["matches"]}
        second_ids = {(x["date"], x["home"], x["away"]) for x in second["matches"]}
        self.assertFalse(first_ids & second_ids)

    def test_offset_must_be_non_negative(self):
        with self.assertRaises(ValueError):
            walk_forward_report(self.rows, "2026-11-20", "2026-12-01", offset=-1)

    def test_score_frequency_is_page_scoped(self):
        report = walk_forward_report(self.rows, "2026-12-01", "2026-12-01")
        self.assertEqual(report["prediction_score_frequency_scope"], "current_page_only")
        self.assertEqual(sum(x["count"] for x in report["prediction_score_frequency"]), 1)


if __name__ == "__main__":
    unittest.main()
