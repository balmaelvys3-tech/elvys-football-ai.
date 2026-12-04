import unittest

from app import detect_schedule_conflicts, fixture_kickoff_info


class FixtureKickoffHandlingTests(unittest.TestCase):
    def test_known_cet_one_time_is_preserved(self):
        kickoff, known = fixture_kickoff_info(
            "2026-12-04", {"time": "19:45"}
        )
        self.assertEqual(kickoff, "2026-12-04T19:45:00+01:00")
        self.assertTrue(known)

    def test_missing_time_is_marked_unknown_not_presented_as_noon(self):
        kickoff, known = fixture_kickoff_info(
            "2026-12-04", {"time": ""}
        )
        self.assertEqual(kickoff, "2026-12-04T12:00:00+01:00")
        self.assertFalse(known)

    def test_schedule_conflict_detects_explicit_team_aliases(self):
        fixtures = [
            {"date": "2026-12-04", "time": "19:00",
             "home": "GA Eagles", "away": "Beta FC", "_league": "LEAGUE_A"},
            {"date": "2026-12-04", "time": "19:00",
             "home": "Gamma FC", "away": "Go Ahead Eagles", "_league": "LEAGUE_B"},
        ]
        conflicts, blocked = detect_schedule_conflicts(fixtures)
        self.assertEqual(blocked, {0, 1})
        self.assertTrue(any(item["team"] in ("GA Eagles", "Go Ahead Eagles")
                            for item in conflicts))

    def test_malformed_time_is_marked_unknown(self):
        _, known = fixture_kickoff_info(
            "2026-12-04", {"time": "99:99"}
        )
        self.assertFalse(known)


if __name__ == "__main__":
    unittest.main()
