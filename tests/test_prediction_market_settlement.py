import unittest

from app import evaluate_saved_markets


class SavedMarketSettlementTests(unittest.TestCase):
    def setUp(self):
        self.prediction = {
            "top_scores": [{"score": "2-1"}],
            "outcomes": {"home_win": 60, "draw": 25, "away_win": 15},
            "markets": {"available": {
                "double_chance": {"1X": 80, "X2": 40, "12": 75},
                "btts": {"yes": 70, "no": 30},
                "over_under": {"2.5": {"over": 65, "under": 35}},
                "european_handicap": {"home_-1": {"home": 30, "draw": 45, "away": 25}},
                "ht_ft": {"1/1": 60, "X/1": 20, "2/2": 20},
                "cards": {"over_under": {"3.5": {"over": 60, "under": 40}}},
                "corners": {"over_under": {"8.5": {"over": 55, "under": 45}}}
            }}
        }
        self.result = {
            "ft_home": "2", "ft_away": "1",
            "ht_home": "1", "ht_away": "0",
            "home_yellow": "2", "away_yellow": "2",
            "home_red": "0", "away_red": "0",
            "home_corners": "5", "away_corners": "5"
        }

    def test_evaluates_each_available_market_separately(self):
        results = evaluate_saved_markets(self.prediction, self.result)
        by_name = {item["market"]: item for item in results}
        self.assertEqual(by_name["Score exact"]["status"], "VALIDÉ")
        self.assertEqual(by_name["1X2"]["status"], "VALIDÉ")
        self.assertEqual(by_name["Double chance"]["status"], "VALIDÉ")
        self.assertEqual(by_name["BTTS"]["status"], "VALIDÉ")
        self.assertEqual(by_name["Over/Under 2.5"]["status"], "VALIDÉ")
        self.assertEqual(by_name["HT/FT"]["status"], "VALIDÉ")
        self.assertEqual(by_name["Cartons O/U 3.5"]["status"], "VALIDÉ")
        self.assertEqual(by_name["Corners O/U 8.5"]["status"], "VALIDÉ")

    def test_missing_real_statistics_are_not_evaluated(self):
        result = {"ft_home": "1", "ft_away": "0"}
        names = {item["market"] for item in evaluate_saved_markets(self.prediction, result)}
        self.assertNotIn("HT/FT", names)
        self.assertFalse(any(name.startswith("Cartons") for name in names))
        self.assertFalse(any(name.startswith("Corners") for name in names))

    def test_no_final_score_means_no_market_settlement(self):
        self.assertEqual(evaluate_saved_markets(self.prediction, {}), [])


if __name__ == "__main__":
    unittest.main()
