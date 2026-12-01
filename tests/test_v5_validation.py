import json
import os
import tempfile
import unittest
from pathlib import Path

import app


class BackendValidationTests(unittest.TestCase):
    def setUp(self):
        handle, self.db_path = tempfile.mkstemp(suffix=".sqlite3")
        os.close(handle)
        app.DB_PATH = self.db_path
        app.init_db()

    def tearDown(self):
        try:
            os.remove(self.db_path)
        except FileNotFoundError:
            pass

    def add_prediction(self, settled=0, home_goals=None, away_goals=None):
        with app.db() as conn:
            conn.execute(
                """
                INSERT INTO predictions (
                    fixture_id, kickoff, league, home, away,
                    prediction_json, created_at, home_goals, away_goals, settled
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "fixture-1", "2026-11-30T18:00:00Z", "eng.1",
                    "Arsenal", "Chelsea",
                    json.dumps({"top_scores": [{"score": "1-0"}]}),
                    "2026-11-30T10:00:00Z", home_goals, away_goals, settled
                )
            )

    def get_prediction(self):
        with app.db() as conn:
            return conn.execute(
                "SELECT * FROM predictions WHERE fixture_id='fixture-1'"
            ).fetchone()

    def test_team_names_are_normalized(self):
        self.assertEqual(app.normalize_name("  Atlético  &  Madrid "), "atletico and madrid")

    def test_valid_score_rejects_missing_or_negative_scores(self):
        self.assertEqual(app.valid_score({"ft_home": "2", "ft_away": "1"}), (2, 1))
        self.assertIsNone(app.valid_score({"ft_home": "", "ft_away": "1"}))
        self.assertIsNone(app.valid_score({"ft_home": "-1", "ft_away": "0"}))

    def test_result_settles_matching_unsettled_prediction(self):
        self.add_prediction()
        result = {
            "_league": "eng.1", "date": "2026-11-30",
            "home": "Arsenal", "away": "Chelsea",
            "ft_home": "2", "ft_away": "0"
        }
        self.assertEqual(app.settle_from_results([result]), 1)
        saved = self.get_prediction()
        self.assertEqual((saved["home_goals"], saved["away_goals"], saved["settled"]), (2, 0, 1))

    def test_result_does_not_settle_wrong_date_or_team(self):
        self.add_prediction()
        wrong_date = {
            "_league": "eng.1", "date": "2026-12-01",
            "home": "Arsenal", "away": "Chelsea",
            "ft_home": "2", "ft_away": "0"
        }
        wrong_team = {
            "_league": "eng.1", "date": "2026-11-30",
            "home": "Arsenal", "away": "Liverpool",
            "ft_home": "2", "ft_away": "0"
        }
        for result in (wrong_date, wrong_team):
            with self.subTest(result=result):
                self.assertEqual(app.settle_from_results([result]), 0)
                self.assertEqual(self.get_prediction()["settled"], 0)

    def test_settled_prediction_is_never_overwritten(self):
        self.add_prediction(settled=1, home_goals=1, away_goals=0)
        result = {
            "_league": "eng.1", "date": "2026-11-30",
            "home": "Arsenal", "away": "Chelsea",
            "ft_home": "0", "ft_away": "3"
        }
        self.assertEqual(app.settle_from_results([result]), 0)
        saved = self.get_prediction()
        self.assertEqual((saved["home_goals"], saved["away_goals"]), (1, 0))


class FrontendContractTests(unittest.TestCase):
    def test_results_and_live_panels_are_present(self):
        html = (Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        for expected in (
            'id="resultsPanel"', 'id="resultsDate"', 'id="resultsMatches"',
            'id="livePanel"', 'id="liveMatches"', "/api/results?date=",
            "function resultCard", "function loadResults"
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, html)


if __name__ == "__main__":
    unittest.main()
