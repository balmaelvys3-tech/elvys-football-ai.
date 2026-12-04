import unittest
from datetime import date

from app import (
    bayesian_shrink_rate,
    elo_ratings,
    league_baseline,
    make_prediction,
    score_distribution,
    team_history,
)


class PredictionQualityTests(unittest.TestCase):
    def setUp(self):
        self.past = [
            {"_league": "TEST_LEAGUE", "date": "2026-11-20", "home": "Alpha FC",
             "away": "Beta FC", "ft_home": "2", "ft_away": "0"},
            {"_league": "TEST_LEAGUE", "date": "2026-11-24", "home": "Gamma FC",
             "away": "Alpha FC", "ft_home": "1", "ft_away": "1"},
            {"_league": "TEST_LEAGUE", "date": "2026-11-27", "home": "Beta FC",
             "away": "Gamma FC", "ft_home": "0", "ft_away": "1"},
            {"_league": "TEST_LEAGUE", "date": "2026-11-29", "home": "Alpha FC",
             "away": "Gamma FC", "ft_home": "3", "ft_away": "1"},
        ]
        self.target_date = "2026-12-01"

    def test_same_day_and_future_results_never_leak_into_features(self):
        contaminated = self.past + [
            {"_league": "TEST_LEAGUE", "date": "2026-12-01", "home": "Alpha FC",
             "away": "Beta FC", "ft_home": "0", "ft_away": "7"},
            {"_league": "TEST_LEAGUE", "date": "2026-12-10", "home": "Alpha FC",
             "away": "Gamma FC", "ft_home": "8", "ft_away": "0"},
        ]
        self.assertEqual(
            league_baseline(self.past, "TEST_LEAGUE", self.target_date),
            league_baseline(contaminated, "TEST_LEAGUE", self.target_date),
        )
        self.assertEqual(
            elo_ratings(self.past, "TEST_LEAGUE", self.target_date),
            elo_ratings(contaminated, "TEST_LEAGUE", self.target_date),
        )
        self.assertEqual(
            team_history(self.past, "Alpha FC", self.target_date, "TEST_LEAGUE"),
            team_history(contaminated, "Alpha FC", self.target_date, "TEST_LEAGUE"),
        )

    def test_score_probabilities_are_valid_and_normalized(self):
        distribution = score_distribution(1.45, 1.10)
        self.assertTrue(distribution)
        self.assertAlmostEqual(
            sum(item["probability"] for item in distribution), 100.0, places=2
        )
        self.assertTrue(all(item["probability"] >= 0 for item in distribution))
        self.assertEqual(len({item["score"] for item in distribution}), len(distribution))

    def test_prediction_has_one_exact_score_and_coherent_1x2(self):
        prediction = make_prediction(
            self.past, "Alpha FC", "Beta FC", self.target_date, "TEST_LEAGUE"
        )
        self.assertEqual(len(prediction["top_scores"]), 1)
        self.assertEqual(len(prediction["top_scores"][0]["score"].split("-")), 2)
        probabilities = prediction["outcomes"]
        self.assertAlmostEqual(
            probabilities["home_win"] + probabilities["draw"] + probabilities["away_win"],
            100.0, places=1
        )
        self.assertAlmostEqual(
            sum(x["probability"] for x in prediction["distribution"]), 100.0, places=2
        )

    def test_api_1x2_outcomes_are_exactly_the_same_as_market_probabilities(self):
        prediction = make_prediction(
            self.past, "Alpha FC", "Beta FC", self.target_date, "TEST_LEAGUE"
        )
        market = prediction["markets"]["available"]["1x2"]
        outcomes = prediction["outcomes"]
        self.assertEqual(outcomes["home_win"], market["1"])
        self.assertEqual(outcomes["draw"], market["X"])
        self.assertEqual(outcomes["away_win"], market["2"])
        self.assertAlmostEqual(sum(outcomes.values()), 100.0, places=2)

    def test_prediction_exposes_core_and_independent_market_sources(self):
        prediction = make_prediction(
            self.past, "Alpha FC", "Beta FC", self.target_date, "TEST_LEAGUE"
        )
        consistency = prediction["market_consistency"]
        self.assertTrue(consistency["score_exact_and_core_markets_share_distribution"])
        self.assertEqual(
            consistency["score_exact_top1"],
            prediction["top_scores"][0]["score"]
        )
        self.assertIn("1x2", consistency["core_markets"])
        self.assertIn("cards", consistency["independent_historical_markets"])

    def test_elo_adjustment_is_shrunk_for_small_team_samples(self):
        from unittest.mock import patch

        rows = [
            {"_league": "TEST_LEAGUE", "date": "2026-11-10", "home": "Alpha FC",
             "away": "Beta FC", "ft_home": "4", "ft_away": "0"},
        ]
        with patch("app.ELO_CONFIDENCE_MATCHES", 10):
            _, _, sample = __import__("app").estimate_rates(
                __import__("app").team_history(rows, "Alpha FC", self.target_date, "TEST_LEAGUE"),
                __import__("app").team_history(rows, "Beta FC", self.target_date, "TEST_LEAGUE"),
                rows, "TEST_LEAGUE", self.target_date, "Alpha FC", "Beta FC"
            )
        self.assertEqual(sample["elo_confidence"], 0.1)
        self.assertEqual(sample["elo_confidence_matches"], 10)

    def test_bayesian_shrinkage_returns_prior_without_history(self):
        self.assertEqual(bayesian_shrink_rate(3.0, 1.4, 0, prior_matches=6), 1.4)

    def test_bayesian_shrinkage_reduces_small_sample_extremes(self):
        small = bayesian_shrink_rate(3.0, 1.4, 2, prior_matches=6)
        large = bayesian_shrink_rate(3.0, 1.4, 20, prior_matches=6)
        self.assertGreater(small, 1.4)
        self.assertLess(small, 3.0)
        self.assertGreater(large, small)
        self.assertLess(large, 3.0)

    def test_bayesian_shrinkage_is_symmetric(self):
        high = bayesian_shrink_rate(2.4, 1.2, 5, prior_matches=6)
        low = bayesian_shrink_rate(0.0, 1.2, 5, prior_matches=6)
        self.assertAlmostEqual(high - 1.2, 1.2 - low, places=10)

    def test_explicit_team_aliases_share_history_and_elo_identity(self):
        rows = [
            {"_league": "TEST_LEAGUE", "date": "2026-11-20",
             "home": "G.A. Eagles", "away": "Beta FC",
             "ft_home": "2", "ft_away": "0"},
            {"_league": "TEST_LEAGUE", "date": "2026-11-24",
             "home": "Gamma FC", "away": "Go Ahead Eagles",
             "ft_home": "1", "ft_away": "1"},
        ]

        history_short = team_history(
            rows, "GA Eagles", self.target_date, "TEST_LEAGUE"
        )
        history_full = team_history(
            rows, "Go Ahead Eagles", self.target_date, "TEST_LEAGUE"
        )
        self.assertEqual(history_short, history_full)
        self.assertEqual(len(history_short), 2)

        ratings, _ = elo_ratings(rows, "TEST_LEAGUE", self.target_date)
        self.assertIn("go ahead eagles", ratings)
        self.assertNotIn("g a eagles", ratings)

    def test_deportivo_alias_does_not_split_team_history(self):
        rows = [
            {"_league": "TEST_LEAGUE", "date": "2026-11-20",
             "home": "Deportivo de La Coruña", "away": "Beta FC",
             "ft_home": "1", "ft_away": "0"},
            {"_league": "TEST_LEAGUE", "date": "2026-11-24",
             "home": "Gamma FC", "away": "Dep. A Coruña",
             "ft_home": "0", "ft_away": "0"},
        ]
        history = team_history(
            rows, "Deportivo La Coruna", self.target_date, "TEST_LEAGUE"
        )
        self.assertEqual(len(history), 2)

    def test_other_competitions_do_not_change_league_baseline(self):
        unrelated = self.past + [
            {"_league": "OTHER_LEAGUE", "date": "2026-11-30", "home": "Alpha FC",
             "away": "Beta FC", "ft_home": "9", "ft_away": "0"}
        ]
        self.assertEqual(
            league_baseline(self.past, "TEST_LEAGUE", self.target_date),
            league_baseline(unrelated, "TEST_LEAGUE", self.target_date),
        )


if __name__ == "__main__":
    unittest.main()
