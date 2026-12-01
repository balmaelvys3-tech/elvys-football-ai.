import unittest

import app
from advanced_markets import derive_advanced_markets


class AdvancedHistoricalMarketsTests(unittest.TestCase):
    def setUp(self):
        self.rows = []
        for index in range(6):
            day = f"2026-11-{index + 1:02d}"
            self.rows.append({
                "_league": "test.league", "date": day,
                "home": "Home FC", "away": f"Opponent {index}",
                "ht_home": "1", "ht_away": "0",
                "ft_home": "2", "ft_away": "0",
                "home_yellow": "1", "away_yellow": "2",
                "home_red": "0", "away_red": "0",
                "home_corners": "5", "away_corners": "4"
            })
            self.rows.append({
                "_league": "test.league", "date": day,
                "home": f"Opponent {index}", "away": "Away FC",
                "ht_home": "0", "ht_away": "1",
                "ft_home": "0", "ft_away": "2",
                "home_yellow": "2", "away_yellow": "3",
                "home_red": "0", "away_red": "0",
                "home_corners": "4", "away_corners": "6"
            })

    def test_htft_is_built_from_home_and_away_team_perspectives(self):
        result = derive_advanced_markets(
            self.rows, "Home FC", "Away FC", "2026-12-01", "test.league"
        )
        self.assertIn("ht_ft", result["available"])
        self.assertGreater(result["available"]["ht_ft"]["1/1"],
                           result["available"]["ht_ft"]["2/2"])
        self.assertAlmostEqual(sum(result["available"]["ht_ft"].values()), 100.0, places=1)

    def test_cards_and_corners_are_estimated_from_prior_samples(self):
        result = derive_advanced_markets(
            self.rows, "Home FC", "Away FC", "2026-12-01", "test.league"
        )
        self.assertIn("cards", result["available"])
        self.assertIn("corners", result["available"])
        self.assertAlmostEqual(result["available"]["cards"]["expected_total"], 4.0)
        self.assertAlmostEqual(result["available"]["corners"]["expected_total"], 9.5)
        for market in ("cards", "corners"):
            for line in result["available"][market]["over_under"].values():
                self.assertAlmostEqual(line["over"] + line["under"], 100.0, places=2)

    def test_future_and_other_league_matches_are_excluded(self):
        rows = list(self.rows) + [
            {
                "_league": "test.league", "date": "2026-12-02",
                "home": "Home FC", "away": "Future",
                "ht_home": "0", "ht_away": "0", "ft_home": "0", "ft_away": "4",
                "home_yellow": "9", "away_yellow": "9", "home_red": "0", "away_red": "0",
                "home_corners": "20", "away_corners": "20"
            },
            {
                "_league": "other.league", "date": "2026-11-20",
                "home": "Home FC", "away": "Away FC",
                "ht_home": "0", "ht_away": "0", "ft_home": "0", "ft_away": "4",
                "home_yellow": "9", "away_yellow": "9", "home_red": "0", "away_red": "0",
                "home_corners": "20", "away_corners": "20"
            }
        ]
        result = derive_advanced_markets(
            rows, "Home FC", "Away FC", "2026-12-01", "test.league"
        )
        self.assertAlmostEqual(result["available"]["corners"]["expected_total"], 9.5)
        self.assertEqual(result["samples"]["cards"]["home_samples"], 6)
        self.assertEqual(result["samples"]["cards"]["away_samples"], 6)


    def test_prediction_api_payload_includes_available_advanced_markets(self):
        prediction = app.make_prediction(
            self.rows, "Home FC", "Away FC", "2026-12-01", "test.league"
        )
        available = prediction["markets"]["available"]
        self.assertIn("ht_ft", available)
        self.assertIn("cards", available)
        self.assertIn("corners", available)
        self.assertIn("Buteurs", prediction["markets"]["unavailable"])

    def test_markets_remain_unavailable_when_samples_are_insufficient(self):
        result = derive_advanced_markets(
            self.rows[:2], "Home FC", "Away FC", "2026-12-01", "test.league"
        )
        self.assertNotIn("ht_ft", result["available"])
        self.assertNotIn("cards", result["available"])
        self.assertIn("HT/FT", result["unavailable"])
        self.assertIn("Cartons", result["unavailable"])
        self.assertIn("Corners", result["unavailable"])


if __name__ == "__main__":
    unittest.main()
