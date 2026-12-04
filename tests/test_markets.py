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

    def test_core_market_source_and_consistency_metadata_are_explicit(self):
        result = derive_markets(self.distribution)
        self.assertTrue(result["consistency"]["core_markets_share_score_distribution"])
        self.assertEqual(
            result["sources"]["1x2"],
            result["sources"]["double_chance"]
        )
        self.assertEqual(
            set(result["consistency"]["independent_historical_markets"]),
            {"ht_ft", "cards", "corners"}
        )

    def test_each_market_probability_is_bounded(self):
        available = derive_markets(self.distribution)["available"]
        for outcome in available["1x2"].values():
            self.assertGreaterEqual(outcome, 0.0)
            self.assertLessEqual(outcome, 100.0)
        for market in ("double_chance", "btts"):
            for probability in available[market].values():
                self.assertGreaterEqual(probability, 0.0)
                self.assertLessEqual(probability, 100.0)
        for lines in (available["over_under"], available["european_handicap"]):
            for outcomes in lines.values():
                for probability in outcomes.values():
                    self.assertGreaterEqual(probability, 0.0)
                    self.assertLessEqual(probability, 100.0)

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
