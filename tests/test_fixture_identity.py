import unittest

from app import canonical_team_name, teams_match, same_fixture_identity, fixture_key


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


if __name__ == "__main__":
    unittest.main()
