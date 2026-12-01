import unittest

from markets import derive_markets


class DerivedMarketsTests(unittest.TestCase):
    def setUp(self):
        self.distribution = [
            {"home_goals": 0, "away_goals": 0, "probability": 10},
            {"home_goals": 1, "away_goals": 0, "probability": 20},
            {"home_goals": 0, "away_goals": 1, "probability": 15},
            {"home_goals": 1, "away_goals": 1, "probability": 25},
            {"home_goals": 2, "away_goals": 1, "probability": 30},
        ]

    def test_one_x_two_sums_to_one_hundred(self):
        markets = derive_markets(self.distribution)["available"]["1x2"]
        self.assertAlmostEqual(sum(markets.values()), 100.0, places=2)

    def test_double_chance_is_derived_consistently(self):
        markets = derive_markets(self.distribution)["available"]
        self.assertAlmostEqual(
            markets["double_chance"]["1X"],
            markets["1x2"]["1"] + markets["1x2"]["X"],
            places=2
        )
        self.assertAlmostEqual(
            markets["double_chance"]["12"],
            markets["1x2"]["1"] + markets["1x2"]["2"],
            places=2
        )

    def test_btts_yes_and_no_are_complements(self):
        btts = derive_markets(self.distribution)["available"]["btts"]
        self.assertAlmostEqual(btts["yes"] + btts["no"], 100.0, places=2)

    def test_over_under_lines_are_complements(self):
        totals = derive_markets(self.distribution)["available"]["over_under"]
        for line in totals.values():
            self.assertAlmostEqual(line["over"] + line["under"], 100.0, places=2)


    def test_handicap_markets_are_complete_three_way_probabilities(self):
        markets = derive_markets(self.distribution)["available"]["european_handicap"]
        self.assertEqual(set(markets), {"home_-2", "home_-1", "home_+1", "home_+2"})
        for outcome in markets.values():
            self.assertAlmostEqual(sum(outcome.values()), 100.0, places=2)

    def test_invalid_distribution_is_not_fabricated(self):
        result = derive_markets([
            {"home_goals": -1, "away_goals": 0, "probability": 50},
            {"home_goals": 0, "away_goals": 0, "probability": float("nan")}
        ])
        self.assertEqual(result["available"], {})
        self.assertIn("HT/FT", result["unavailable"])

    def test_unavailable_markets_are_not_fabricated(self):
        result = derive_markets(self.distribution)
        self.assertIn("HT/FT", result["unavailable"])
        self.assertIn("Buteurs", result["unavailable"])
        self.assertIn("Cartons", result["unavailable"])
        self.assertIn("Corners", result["unavailable"])
        self.assertEqual(result["data_quality"]["injuries"], "unknown")
        self.assertEqual(result["data_quality"]["pitch"], "unknown")


if __name__ == "__main__":
    unittest.main()
