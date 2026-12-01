import unittest

import app
from context_analysis import derive_match_context


class MatchContextTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            {"_league": "league.one", "date": "2026-11-01", "home": "Home FC", "away": "Alpha", "ft_home": "1", "ft_away": "0"},
            {"_league": "league.one", "date": "2026-11-15", "home": "Home FC", "away": "Beta", "ft_home": "2", "ft_away": "0"},
            {"_league": "league.one", "date": "2026-11-25", "home": "Home FC", "away": "Gamma", "ft_home": "1", "ft_away": "0"},
            {"_league": "league.one", "date": "2026-11-03", "home": "Delta", "away": "Away FC", "ft_home": "2", "ft_away": "0"},
            {"_league": "league.one", "date": "2026-11-20", "home": "Epsilon", "away": "Away FC", "ft_home": "1", "ft_away": "0"},
            {"_league": "league.one", "date": "2026-11-27", "home": "Zeta", "away": "Away FC", "ft_home": "2", "ft_away": "0"},
            {"_league": "league.one", "date": "2026-10-20", "home": "Home FC", "away": "Away FC", "ft_home": "1", "ft_away": "1"},
            {"_league": "league.one", "date": "2026-12-02", "home": "Home FC", "away": "Away FC", "ft_home": "0", "ft_away": "5"},
            {"_league": "other.league", "date": "2026-11-29", "home": "Home FC", "away": "Away FC", "ft_home": "0", "ft_away": "5"}
        ]

    def test_standings_and_points_gap_use_only_prior_same_competition_results(self):
        result = derive_match_context(
            self.rows, "Home FC", "Away FC", "2026-12-01", "league.one"
        )
        self.assertIsNotNone(result["standings"])
        self.assertEqual(result["standings"]["home"]["position"], 1)
        self.assertGreater(result["standings"]["home"]["points"],
                           result["standings"]["away"]["points"])

    def test_rest_days_and_recent_schedule_are_calculated(self):
        result = derive_match_context(
            self.rows, "Home FC", "Away FC", "2026-12-01", "league.one"
        )
        self.assertEqual(result["rest_and_schedule"]["home"]["days_since_last_recorded_match"], 6)
        self.assertEqual(result["rest_and_schedule"]["away"]["days_since_last_recorded_match"], 4)
        self.assertEqual(result["rest_and_schedule"]["away"]["matches_last_14_days"], 2)


    def test_prediction_payload_contains_match_context(self):
        prediction = app.make_prediction(
            self.rows, "Home FC", "Away FC", "2026-12-01", "league.one"
        )
        self.assertEqual(prediction["context"]["standings"]["home"]["position"], 1)
        self.assertEqual(prediction["context"]["head_to_head"]["matches_available"], 1)

    def test_head_to_head_is_normalized_to_upcoming_fixture_order(self):
        result = derive_match_context(
            self.rows, "Home FC", "Away FC", "2026-12-01", "league.one"
        )
        self.assertEqual(result["head_to_head"]["matches_available"], 1)
        self.assertEqual(result["head_to_head"]["last_results"][0]["score"], "1-1")
        self.assertEqual(result["head_to_head"]["last_results"][0]["result"], "X")


if __name__ == "__main__":
    unittest.main()
