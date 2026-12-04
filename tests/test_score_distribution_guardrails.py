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

    def test_dixon_coles_uses_standard_positive_factors_at_parameter_bounds(self):
        lh, la = 3.8, 3.5
        for rho in (-0.15, 0.05):
            with patch.object(app, "DIXON_COLES_RHO", rho):
                distribution = app.score_distribution(lh, la)

            probabilities = {item["score"]: item["probability"] for item in distribution}
            # Dividing by the independent Poisson probabilities removes the
            # common normalization constant. The 2-2 cell has no DC correction.
            reference = probabilities["2-2"] / (
                app.poisson(2, lh) * app.poisson(2, la)
            )
            expected_factors = {
                "0-0": 1 - lh * la * rho,
                "0-1": 1 + lh * rho,
                "1-0": 1 + la * rho,
                "1-1": 1 - rho,
            }
            for score, expected in expected_factors.items():
                self.assertGreater(expected, 0)
                inferred = probabilities[score] / (
                    app.poisson(int(score[0]), lh)
                    * app.poisson(int(score[2]), la)
                ) / reference
                self.assertAlmostEqual(inferred, expected, places=3)

            self.assertAlmostEqual(sum(probabilities.values()), 100.0, places=2)
            self.assertTrue(all(math.isfinite(value) and value >= 0
                                for value in probabilities.values()))


if __name__ == "__main__":
    unittest.main()
