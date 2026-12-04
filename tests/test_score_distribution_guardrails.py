import math
import unittest
from unittest.mock import patch

import app


class ScoreDistributionGuardrailTests(unittest.TestCase):
    def test_distribution_is_normalized_and_sorted(self):
        distribution = app.score_distribution(2.7, 2.4)
        self.assertAlmostEqual(sum(x["probability"] for x in distribution), 100.0, places=2)
        probabilities = [x["probability"] for x in distribution]
        self.assertEqual(probabilities, sorted(probabilities, reverse=True))

    def test_default_grid_includes_high_score_tail(self):
        with patch.object(app, "MAX_GOALS", 10):
            distribution = app.score_distribution(3.5, 3.2)
        scores = {item["score"] for item in distribution}
        self.assertIn("10-10", scores)
        self.assertIn("10-0", scores)
        self.assertTrue(all(math.isfinite(item["probability"]) for item in distribution))
        self.assertTrue(all(item["probability"] >= 0 for item in distribution))

    def test_probabilities_remain_finite_for_high_expected_goals(self):
        distribution = app.score_distribution(3.8, 3.5)
        self.assertAlmostEqual(sum(x["probability"] for x in distribution), 100.0, places=2)
        self.assertTrue(all(math.isfinite(x["probability"]) for x in distribution))


if __name__ == "__main__":
    unittest.main()
