"""Optional live smoke test for the Neon PostgreSQL adapter.

Set DATABASE_URL in the environment to enable this test. It writes only
one uniquely named temporary row and removes it in a finally block.
"""
import os
import unittest
import uuid
from datetime import datetime, timezone


@unittest.skipUnless(
    os.getenv("DATABASE_URL", "").strip(),
    "DATABASE_URL is not configured; live Neon test skipped",
)
class NeonPostgresIntegrationTests(unittest.TestCase):
    def test_insert_read_upsert_and_cleanup(self):
        # Import only after checking the environment: app.init_db() runs on import.
        import app

        fixture_id = "neon-smoke-" + uuid.uuid4().hex
        now = datetime.now(timezone.utc).isoformat()
        try:
            with app.db() as conn:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO predictions
                    (fixture_id, kickoff, league, home, away, prediction_json,
                     created_at, home_goals, away_goals, settled)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (fixture_id, now, "neon-smoke-test", "Home test", "Away test",
                     "{}", now, None, None, 0),
                )
                row = conn.execute(
                    "SELECT fixture_id, league, settled FROM predictions WHERE fixture_id = ?",
                    (fixture_id,),
                ).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row["fixture_id"], fixture_id)
                self.assertEqual(row["league"], "neon-smoke-test")
                self.assertEqual(row["settled"], 0)

                conn.execute(
                    """
                    INSERT OR REPLACE INTO prediction_settlements
                    (fixture_id, result_json, settled_at) VALUES (?, ?, ?)
                    """,
                    (fixture_id, '{"smoke_test": true}', now),
                )
                settlement = conn.execute(
                    "SELECT result_json FROM prediction_settlements WHERE fixture_id = ?",
                    (fixture_id,),
                ).fetchone()
                self.assertEqual(settlement["result_json"], '{"smoke_test": true}')
        finally:
            with app.db() as conn:
                conn.execute(
                    "DELETE FROM prediction_settlements WHERE fixture_id = ?",
                    (fixture_id,),
                )
                conn.execute(
                    "DELETE FROM predictions WHERE fixture_id = ?",
                    (fixture_id,),
                )


if __name__ == "__main__":
    unittest.main()
