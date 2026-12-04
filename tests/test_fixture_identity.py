import unittest

from app import (canonical_team_name, teams_match, same_fixture_identity, fixture_key,\n                 matching_result_for_prediction)


class FixtureIdentityTests(unittest.TestCase):
    def test_known_go_ahead_eagles_aliases_match(self):
        self.assertEqual(canonical_team_name("G.A. Eagles"), "go ahead eagles")
        self.assertTrue(teams_match("G.A. Eagles", "Go Ahead Eagles"))

    def test_top_oss_short_name_matches(self):
        self.assertTrue(teams_match("TOP Oss", "Oss"))

    def test_fixture_key_is_stable_for_known_aliases(self):
        self.assertEqual(
            fixture_key("NED_CUP", "2026-12-01", "Go Ahead Eagles", "TOP Oss"),
            fixture_key("NED_CUP", "2026-12-01", "G.A. Eagles", "Oss")
        )

    def test_fixture_identity_requires_same_competition_date_and_orientation(self):
        self.assertTrue(same_fixture_identity(
            "NED_CUP", "2026-12-01", "Go Ahead Eagles", "TOP Oss",
            "NED_CUP", "2026-12-01T19:00:00", "G.A. Eagles", "Oss"
        ))
        self.assertFalse(same_fixture_identity(
            "NED_CUP", "2026-12-01", "Go Ahead Eagles", "TOP Oss",
            "NED_CUP", "2026-12-02", "G.A. Eagles", "Oss"
        ))
        self.assertFalse(same_fixture_identity(
            "NED_CUP", "2026-12-01", "Go Ahead Eagles", "TOP Oss",
            "NED_CUP", "2026-12-01", "Oss", "G.A. Eagles"
        ))

    def test_similar_generic_words_do_not_merge_different_teams(self):
        self.assertFalse(teams_match("Eagles", "Go Ahead Eagles"))
        self.assertFalse(teams_match("Oss", "Osasuna"))



    def test_deportivo_la_coruna_abbreviation_matches_without_generic_alias(self):
        self.assertEqual(canonical_team_name("Dep. A Coruna"), "deportivo la coruna")
        self.assertTrue(teams_match("Dep. A Coruna", "Deportivo La Coruna"))
        self.assertFalse(teams_match("Deportivo", "Deportivo La Coruna"))

    def test_fixture_key_is_stable_for_deportivo_la_coruna_alias(self):
        self.assertEqual(
            fixture_key("ESP_CUP", "2026-12-02", "Portugalete", "Dep. A Coruna"),
            fixture_key("ESP_CUP", "2026-12-02", "Portugalete", "Deportivo La Coruna")
        )

    def test_matching_result_refuses_conflicting_final_scores(self):
        prediction = {
            "league": "ESP_CUP", "kickoff": "2026-12-02T18:00:00",
            "home": "Portugalete", "away": "Dep. A Coruna"
        }
        results = [
            ((2, 1), {"_league": "ESP_CUP", "date": "2026-12-02",
                      "home": "Portugalete", "away": "Deportivo La Coruna"}),
            ((3, 1), {"_league": "ESP_CUP", "date": "2026-12-02",
                      "home": "Portugalete", "away": "Deportivo La Coruna"})
        ]
        self.assertIsNone(matching_result_for_prediction(prediction, results))

    def test_matching_result_prefers_richer_duplicate_with_same_score(self):
        prediction = {
            "league": "ESP_CUP", "kickoff": "2026-12-02T18:00:00",
            "home": "Portugalete", "away": "Dep. A Coruna"
        }
        basic = {"_league": "ESP_CUP", "date": "2026-12-02",
                 "home": "Portugalete", "away": "Deportivo La Coruna"}
        rich = dict(basic, home_corners="4", away_corners="6",
                    home_yellow="2", away_yellow="1")
        score, chosen = matching_result_for_prediction(
            prediction, [((2, 1), basic), ((2, 1), rich)]
        )
        self.assertEqual(score, (2, 1))
        self.assertEqual(chosen, rich)
\nif __name__ == "__main__":
    unittest.main()
