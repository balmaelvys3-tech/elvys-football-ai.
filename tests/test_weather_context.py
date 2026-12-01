import unittest

from weather_context import derive_weather_context


class WeatherContextTests(unittest.TestCase):
    def test_missing_coordinates_never_guesses_weather(self):
        result = derive_weather_context({"date": "2026-12-03"})
        self.assertFalse(result["available"])
        self.assertEqual(result["status"], "missing_stadium_coordinates")

    def test_invalid_coordinates_are_rejected_without_request(self):
        result = derive_weather_context({
            "date": "2026-12-03", "latitude": 120, "longitude": 2
        })
        self.assertFalse(result["available"])
        self.assertEqual(result["status"], "invalid_coordinates")

    def test_valid_forecast_is_returned_as_context_only(self):
        def fake_get_json(params):
            self.assertEqual(params["start_date"], "2026-12-03")
            return {"daily": {
                "time": ["2026-12-03"],
                "temperature_2m_mean": [29.4],
                "precipitation_sum": [1.2],
                "precipitation_probability_max": [40],
                "wind_speed_10m_max": [18.0]
            }}

        result = derive_weather_context({
            "date": "2026-12-03", "latitude": 12.37, "longitude": -1.52
        }, get_json=fake_get_json)
        self.assertTrue(result["available"])
        self.assertEqual(result["temperature_mean_c"], 29.4)
        self.assertIn("non intégrée", result["note"])

    def test_zero_coordinates_are_valid_values(self):
        result = derive_weather_context(
            {"date": "2026-12-03", "latitude": 0, "longitude": 0},
            get_json=lambda params: {"daily": {"time": ["2026-12-03"]}}
        )
        self.assertTrue(result["available"])

    def test_missing_forecast_is_unavailable(self):
        result = derive_weather_context(
            {"date": "2026-12-03", "lat": 12.0, "lon": 1.0},
            get_json=lambda params: {"daily": {"time": []}}
        )
        self.assertFalse(result["available"])
        self.assertEqual(result["status"], "forecast_unavailable")


if __name__ == "__main__":
    unittest.main()
