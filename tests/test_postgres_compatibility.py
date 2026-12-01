import unittest

import app


class FakeCursor:
    def __init__(self):
        self.query = None
        self.params = None
        self.description = None

    def execute(self, query, params):
        self.query = query
        self.params = params


class PostgresCompatibilityTests(unittest.TestCase):
    def test_insert_or_ignore_becomes_postgres_on_conflict(self):
        cursor = FakeCursor()
        app.PostgresCursor(cursor).execute(
            """
            INSERT OR IGNORE INTO predictions
            (fixture_id, kickoff, league) VALUES (?, ?, ?)
            """,
            ("fixture-1", "2026-12-01T18:00:00Z", "test.league")
        )
        self.assertIn("INSERT INTO predictions", cursor.query)
        self.assertIn("ON CONFLICT (fixture_id) DO NOTHING", cursor.query)
        self.assertNotIn("?", cursor.query)
        self.assertEqual(
            cursor.params,
            ("fixture-1", "2026-12-01T18:00:00Z", "test.league")
        )

    def test_insert_or_replace_becomes_postgres_upsert(self):
        cursor = FakeCursor()
        app.PostgresCursor(cursor).execute(
            """
            INSERT OR REPLACE INTO prediction_settlements
            (fixture_id, result_json, settled_at) VALUES (?, ?, ?)
            """,
            ("fixture-1", "{}", "2026-12-01T18:00:00Z")
        )
        self.assertIn("INSERT INTO prediction_settlements", cursor.query)
        self.assertIn("ON CONFLICT (fixture_id) DO UPDATE SET", cursor.query)
        self.assertIn("result_json=EXCLUDED.result_json", cursor.query)
        self.assertNotIn("?", cursor.query)

    def test_hybrid_row_supports_column_names_and_numeric_indexes(self):
        row = app.HybridRow((("fixture_id", "fixture-1"), ("settled", 0)))
        self.assertEqual(row["fixture_id"], "fixture-1")
        self.assertEqual(row[0], "fixture-1")
        self.assertEqual(row[1], 0)


if __name__ == "__main__":
    unittest.main()
