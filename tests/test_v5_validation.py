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

    def test_schedule_conflict_flags_all_matches_for_team_at_same_kickoff(self):
        fixtures = [
            {"date": "2026-12-01", "time": "19:00:00", "_league": "bol.1",
             "home": "Real Oruro", "away": "ABB"},
            {"date": "2026-12-01", "time": "19:00", "_league": "bol.1",
             "home": "Real Oruro", "away": "Academia del Balompie"},
            {"date": "2026-12-01", "time": "20:00", "_league": "bol.1",
             "home": "Real Oruro", "away": "Club C"},
        ]
        conflicts, blocked = app.detect_schedule_conflicts(fixtures)
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["team"], "Real Oruro")
        self.assertEqual(blocked, {0, 1})

    def test_schedule_conflicts_do_not_cross_dates_or_kickoff_times(self):
        fixtures = [
            {"date": "2026-12-01", "time": "19:00", "home": "Team A", "away": "Team B"},
            {"date": "2026-12-01", "time": "19:01", "home": "Team A", "away": "Team C"},
            {"date": "2026-12-02", "time": "19:00", "home": "Team A", "away": "Team D"},
        ]
        conflicts, blocked = app.detect_schedule_conflicts(fixtures)
        self.assertEqual(conflicts, [])
        self.assertEqual(blocked, set())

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



    def test_status_discloses_unavailable_context_factors(self):
        from unittest.mock import patch
        with patch.object(app, "data_tree", return_value=(["fixtures.csv"], ["results.csv"])):
            response = app.status()
        factors = response["factor_availability"]
        for key in ("injuries", "suspensions", "lineups", "pitch", "weather", "motivation", "referee"):
            with self.subTest(factor=key):
                self.assertIn(factors[key], ("not_available", "optional_open_meteo_requires_fixture_stadium_coordinates"))
    def test_data_quality_audit_counts_missing_fields_invalid_scores_and_duplicates(self):
        original_tree, original_fetch = app.data_tree, app.fetch_many
        fixtures_path = "data/eng.1/fixtures_2025-26.csv"
        results_path = "data/eng.1/results_2025-26.csv"
        fixture_rows = [
            {"date":"2026-12-01","home":"A","away":"B"},
            {"date":"2026-12-01","home":"A","away":"B"},
            {"date":"","home":"","away":"C"}
        ]
        result_rows = [
            {"date":"2026-11-01","home":"A","away":"B","ft_home":"2","ft_away":"1"},
            {"date":"2026-11-01","home":"A","away":"B","ft_home":"x","ft_away":"1"}
        ]
        app.data_tree = lambda: ([fixtures_path], [results_path])
        source_rows = {fixtures_path: fixture_rows, results_path: result_rows}
        app.fetch_many = lambda paths: (
            {path: source_rows[path] for path in paths if path in source_rows}, []
        )
        try:
            result = app.data_quality()
        finally:
            app.data_tree, app.fetch_many = original_tree, original_fetch
        self.assertEqual(result["competitions_scanned"], 1)
        totals = result["totals"]
        self.assertEqual(totals["fixtures"], 3)
        self.assertEqual(totals["fixtures_missing_teams"], 1)
        self.assertEqual(totals["fixtures_missing_dates"], 1)
        self.assertEqual(totals["duplicate_fixtures"], 1)
        self.assertEqual(totals["results"], 2)
        self.assertEqual(totals["results_invalid_scores"], 1)
        self.assertEqual(totals["duplicate_results"], 1)
        self.assertEqual(totals["results_with_ht_scores"], 0)
        self.assertEqual(totals["results_with_cards"], 0)
        self.assertEqual(totals["results_with_corners"], 0)
        self.assertEqual(result["coverage"]["half_time"], 0.0)
        self.assertIsNone(result["coverage"]["cards"]) if totals["results"] == 0 else self.assertEqual(result["coverage"]["cards"], 0.0)


class LiveScoreboardParserTests(unittest.TestCase):
    def test_detects_live_state_and_name_variants(self):
        self.assertTrue(app._is_espn_event_live({"status":{"type":{"state":"in"}}}))
        self.assertTrue(app._is_espn_event_live({"status":{"type":{"name":"STATUS_IN_PROGRESS"}}}))

    def test_reads_status_from_competition_fallback(self):
        event = {"competitions":[{"status":{"type":{"state":"in"}}}]}
        self.assertTrue(app._is_espn_event_live(event))

    def test_does_not_mark_scheduled_or_finished_events_live(self):
        for state in ("pre", "post"):
            self.assertFalse(app._is_espn_event_live({"status":{"type":{"state":state}}}))

    def test_finished_status_requires_final_numeric_score(self):
        event = {"status":{"type":{"state":"post"}},"competitions":[{"competitors":[
            {"homeAway":"home","score":"3","team":{"displayName":"Home FC"}},
            {"homeAway":"away","score":"1","team":{"displayName":"Away FC"}}
        ]}]}
        self.assertTrue(app._is_espn_event_finished(event))
        event["competitions"][0]["competitors"][1]["score"] = "—"
        self.assertFalse(app._is_espn_event_finished(event))

    def test_parses_finished_events_separately_from_live(self):
        payload = {"events":[{"id":"final-1","date":"2026-12-01T17:00:00Z",
            "status":{"type":{"state":"post","detail":"Final"}},
            "competitions":[{"competitors":[
                {"homeAway":"home","score":"3","team":{"displayName":"Home FC"}},
                {"homeAway":"away","score":"1","team":{"displayName":"Away FC"}}
            ]}]}]}
        finished = app._parse_espn_finished_events(payload, "Test League", "ESPN test")
        self.assertEqual(len(finished), 1)
        self.assertEqual(finished[0]["actual_score"], "3-1")
        self.assertEqual(finished[0]["date"], "2026-12-01")
        self.assertEqual(app._parse_espn_live_events(payload, "Test League", "ESPN test"), [])

    def test_parses_score_and_clock(self):
        payload = {"events":[{"id":"123","date":"2026-12-01T17:00:00Z",
            "status":{"type":{"state":"in","displayClock":"71:00","detail":"2nd Half"}},
            "competitions":[{"competitors":[
                {"homeAway":"home","score":"2","team":{"displayName":"Home FC"}},
                {"homeAway":"away","score":"1","team":{"displayName":"Away FC"}}
            ]}]}]}
        games = app._parse_espn_live_events(payload, "Test League", "ESPN test")
        self.assertEqual(len(games), 1)
        self.assertEqual((games[0]["home_score"], games[0]["away_score"]), ("2", "1"))
        self.assertEqual(games[0]["minute"], "71:00")


class FrontendContractTests(unittest.TestCase):
    def test_results_and_live_panels_are_present(self):
        html = (Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        for expected in (
            'id="resultsPanel"', 'id="resultsDate"', 'id="resultsMatches"',
            'id="livePanel"', 'id="liveMatches"', "/api/results?date=",
            'id="performanceDetails"', 'id="top5Hit"', 'id="outcomeHit"',
            'id="scoreLogLoss"', 'id="outcomeBrier"', 'id="performanceCoverage"', 'id="leaguePerformance"', 'id="probabilityCalibration"', 'id="monthlyPerformance"', 'id="dataQuality"', 'function loadDataQuality', 'Tirs cadrés disponibles',
            "function metricValue", "function loadPerformance", "function loadLeaguePerformance", "function loadProbabilityCalibration", "function loadMonthlyPerformance", "function loadDataQuality",
            "<details open style=", "Aucune probabilité valide disponible pour cette classe.", "predictions_with_valid_1x2",
            "function resultCard", "function loadResults", "successful_scoreboards", "ESPN CDN"
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, html)


class PredictionEngineTests(unittest.TestCase):
    def test_score_distribution_is_complete_normalized_and_sorted(self):
        distribution = app.score_distribution(1.4, 1.1)
        self.assertEqual(len(distribution), (app.MAX_GOALS + 1) ** 2)
        self.assertAlmostEqual(sum(x["probability"] for x in distribution), 100.0, delta=0.02)
        probabilities = [x["probability"] for x in distribution]
        self.assertEqual(probabilities, sorted(probabilities, reverse=True))
        self.assertTrue(all(x["probability"] >= 0 for x in distribution))
        self.assertEqual(len({x["score"] for x in distribution}), (app.MAX_GOALS + 1) ** 2)

    def test_prediction_uses_only_prior_matches_in_same_competition(self):
        rows = [
            {"_league": "eng.1", "date": "2026-11-01", "home": "Arsenal", "away": "Liverpool", "ft_home": "2", "ft_away": "1"},
            {"_league": "eng.1", "date": "2026-11-02", "home": "Tottenham", "away": "Chelsea", "ft_home": "0", "ft_away": "1"},
            {"_league": "eng.1", "date": "2026-11-30", "home": "Arsenal", "away": "Chelsea", "ft_home": "4", "ft_away": "0"},
            {"_league": "eng.1", "date": "2026-12-02", "home": "Chelsea", "away": "Arsenal", "ft_home": "0", "ft_away": "3"},
            {"_league": "esp.1", "date": "2026-11-03", "home": "Arsenal", "away": "Chelsea", "ft_home": "5", "ft_away": "0"},
        ]
        prediction = app.make_prediction(rows, "Arsenal", "Chelsea", "2026-11-30", "eng.1")
        self.assertEqual(prediction["sample"]["home_history_matches"], 1)
        self.assertEqual(prediction["sample"]["away_history_matches"], 1)
        self.assertEqual(prediction["sample"]["league_matches_used"], 2)
        self.assertEqual(prediction["sample"]["elo_matches_used"], 2)


    def test_prediction_returns_one_primary_exact_score(self):
        prediction = app.make_prediction(
            [], "Home FC", "Away FC", "2099-01-01", "test.league"
        )
        self.assertEqual(len(prediction["top_scores"]), 1)
        self.assertIn("score", prediction["top_scores"][0])
        self.assertIn("probability", prediction["top_scores"][0])

    def test_expected_goal_rates_stay_within_model_limits(self):
        home_rate, away_rate, _ = app.estimate_rates(
            [], [], [], "eng.1", "2026-11-30", "Arsenal", "Chelsea"
        )
        self.assertGreaterEqual(home_rate, 0.20)
        self.assertLessEqual(home_rate, 3.8)
        self.assertGreaterEqual(away_rate, 0.20)
        self.assertLessEqual(away_rate, 3.5)


class V5ApiRegressionTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        handle, self.db_path = tempfile.mkstemp(suffix=".sqlite3")
        os.close(handle)
        self.old_db_path = app.DB_PATH
        app.DB_PATH = self.db_path
        app.init_db()
        self.addCleanup(self.restore_database)
        self.patch = patch

    def restore_database(self):
        app.DB_PATH = self.old_db_path
        try:
            os.remove(self.db_path)
        except FileNotFoundError:
            pass

    def prediction_count(self):
        with app.db() as conn:
            return conn.execute("SELECT COUNT(*) FROM predictions").fetchone()[0]

    def test_historical_results_never_create_a_new_prediction(self):
        result_row = {
            "date": "2026-11-30", "home": "Arsenal", "away": "Chelsea",
            "ft_home": "2", "ft_away": "0"
        }
        path = "data/eng.1/results_2627.csv"
        with self.patch.object(app, "data_tree", return_value=([], [path])), \
             self.patch.object(app, "fetch_many", return_value=({path: [result_row]}, [])):
            response = app.historical_results("2026-11-30")
        self.assertEqual(response["count"], 1)
        self.assertFalse(response["matches"][0]["prediction_saved"])
        self.assertEqual(response["matches"][0]["actual_score"], "2-0")
        self.assertEqual(self.prediction_count(), 0)

    def test_fixtures_endpoint_does_not_predict_a_past_match(self):
        path = "data/eng.1/fixtures_2627.csv"
        fixture = {"date": "2020-01-01", "time": "18:00", "home": "Arsenal", "away": "Chelsea"}
        with self.patch.object(app, "data_tree", return_value=([path], ["data/eng.1/results_2627.csv"])), \
             self.patch.object(app, "fetch_many", return_value=({path: [fixture]}, [])), \
             self.patch.object(app, "pending_leagues", return_value=set()), \
             self.patch.object(app, "load_results_for_leagues", return_value=([], [])):
            response = app.fixtures("2020-01-01")
        self.assertEqual(response["fixtures"], [])
        self.assertEqual(self.prediction_count(), 0)

    def test_fixture_prediction_is_saved_and_reused(self):
        path = "data/eng.1/fixtures_2627.csv"
        fixture = {"date": "2099-01-01", "time": "18:00", "home": "Arsenal", "away": "Chelsea"}
        with self.patch.object(app, "data_tree", return_value=([path], ["data/eng.1/results_2627.csv"])), \
             self.patch.object(app, "fetch_many", return_value=({path: [fixture]}, [])), \
             self.patch.object(app, "pending_leagues", return_value=set()), \
             self.patch.object(app, "load_results_for_leagues", return_value=([], [])):
            first = app.fixtures("2099-01-01")
            second = app.fixtures("2099-01-01")
        self.assertEqual(len(first["fixtures"]), 1)
        self.assertEqual(len(second["fixtures"]), 1)
        self.assertEqual(first["fixtures"][0]["predictions"], second["fixtures"][0]["predictions"])
        self.assertEqual(self.prediction_count(), 1)

    def test_fixture_endpoint_excludes_conflicts_without_saving_predictions(self):
        path = "data/bol.1/fixtures_2627.csv"
        fixtures = [
            {"date": "2099-01-01", "time": "19:00", "home": "Real Oruro", "away": "ABB"},
            {"date": "2099-01-01", "time": "19:00:00", "home": "Real Oruro", "away": "Academia del Balompie"},
        ]
        with self.patch.object(app, "data_tree", return_value=([path], [])), \
             self.patch.object(app, "fetch_many", return_value=({path: fixtures}, [])), \
             self.patch.object(app, "pending_leagues", return_value=set()), \
             self.patch.object(app, "load_results_for_leagues", return_value=([], [])):
            response = app.fixtures("2099-01-01")
        self.assertEqual(response["fixtures"], [])
        self.assertEqual(response["excluded_schedule_conflict_fixtures"], 2)
        self.assertEqual(len(response["schedule_conflicts"]), 1)
        self.assertEqual(self.prediction_count(), 0)

    def test_invalid_api_dates_are_rejected(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as fixtures_error:
            app.fixtures("30-11-2026")
        with self.assertRaises(HTTPException) as results_error:
            app.historical_results("30-11-2026")
        self.assertEqual(fixtures_error.exception.status_code, 400)
        self.assertEqual(results_error.exception.status_code, 400)



class PerformanceMetricsTests(unittest.TestCase):
    def setUp(self):
        handle, self.db_path = tempfile.mkstemp(suffix=".sqlite3")
        os.close(handle)
        self.old_db_path = app.DB_PATH
        app.DB_PATH = self.db_path
        app.init_db()

    def tearDown(self):
        app.DB_PATH = self.old_db_path
        try:
            os.remove(self.db_path)
        except FileNotFoundError:
            pass

    def test_top_five_metric_uses_full_distribution_but_top_one_stays_unique(self):
        distribution = [
            {"score": "2-0", "probability": 30.0},
            {"score": "1-0", "probability": 20.0},
            {"score": "1-1", "probability": 15.0},
            {"score": "0-1", "probability": 10.0},
            {"score": "2-1", "probability": 8.0},
            {"score": "0-0", "probability": 7.0}
        ]
        prediction = {
            "top_scores": [{"score": "2-0", "probability": 30.0}],
            "distribution": distribution,
            "outcomes": {"home_win": 60.0, "draw": 20.0, "away_win": 20.0}
        }
        with app.db() as conn:
            conn.execute("""
                INSERT INTO predictions (
                    fixture_id,kickoff,league,home,away,prediction_json,
                    created_at,home_goals,away_goals,settled
                ) VALUES (?,?,?,?,?,?,?,?,?,1)
            """, (
                "metric-fixture", "2026-12-01T12:00:00Z", "test.league",
                "Home", "Away", json.dumps(prediction),
                "2026-12-01T10:00:00Z", 0, 1
            ))

        metrics = app.performance()
        self.assertEqual(metrics["top1_exact_hits"], 0)
        self.assertEqual(metrics["top5_exact_hits"], 1)
        self.assertEqual(metrics["top5_exact_rate"], 100.0)
        self.assertEqual(metrics["matches_settled"], 1)

    def test_performance_uses_separate_coverage_denominators(self):
        full_distribution = [
            {"score": f"{h}-{a}", "probability": 100.0 - index}
            for index, (h, a) in enumerate(
                ( (h, a) for h in range(9) for a in range(9) )
            )
        ]
        complete = {
            "top_scores": [{"score": "8-7", "probability": 21.0}],
            "distribution": full_distribution,
            "outcomes": {"home_win": 60.0, "draw": 20.0, "away_win": 20.0}
        }
        incomplete = {"top_scores": [], "distribution": [], "outcomes": {}}
        with app.db() as conn:
            for fixture, prediction, home_goals, away_goals in (
                ("complete", complete, 8, 7),
                ("incomplete", incomplete, 1, 1),
            ):
                conn.execute("""
                    INSERT INTO predictions (
                        fixture_id,kickoff,league,home,away,prediction_json,
                        created_at,home_goals,away_goals,settled
                    ) VALUES (?,?,?,?,?,?,?,?,?,1)
                """, (
                    fixture, "2026-12-01T12:00:00Z", "test.league",
                    "Home", "Away", json.dumps(prediction),
                    "2026-12-01T10:00:00Z", home_goals, away_goals
                ))

        metrics = app.performance()
        self.assertEqual(metrics["matches_settled"], 2)
        self.assertEqual(metrics["top1_evaluated"], 1)
        self.assertEqual(metrics["top5_evaluated"], 1)
        self.assertEqual(metrics["score_distribution_evaluated"], 1)
        self.assertEqual(metrics["outcome_evaluated"], 1)
        self.assertEqual(metrics["top1_exact_rate"], 100.0)
        self.assertEqual(metrics["top5_exact_rate"], 0.0)
        self.assertEqual(metrics["outcome_accuracy"], 100.0)

    def test_performance_ignores_malformed_probabilities_without_crashing(self):
        prediction = {
            "top_scores": [{"score": "1-0"}],
            "distribution": [
                {"score": "1-0", "probability": "not-a-number"},
                {"score": "0-0", "probability": float("nan")}
            ],
            "outcomes": {"home_win": 50, "draw": None, "away_win": 20}
        }
        with app.db() as conn:
            conn.execute("""
                INSERT INTO predictions (
                    fixture_id,kickoff,league,home,away,prediction_json,
                    created_at,home_goals,away_goals,settled
                ) VALUES (?,?,?,?,?,?,?,?,?,1)
            """, (
                "malformed", "2026-12-01T12:00:00Z", "test.league",
                "Home", "Away", json.dumps(prediction),
                "2026-12-01T10:00:00Z", 1, 0
            ))
        metrics = app.performance()
        self.assertEqual(metrics["matches_settled"], 1)
        self.assertEqual(metrics["top1_evaluated"], 1)
        self.assertEqual(metrics["top5_evaluated"], 0)
        self.assertEqual(metrics["score_distribution_evaluated"], 0)
        self.assertEqual(metrics["outcome_evaluated"], 0)
        self.assertIsNone(metrics["top5_exact_rate"])
        self.assertIsNone(metrics["outcome_brier_score"])


    def test_performance_is_grouped_by_competition_with_separate_coverage(self):
        with app.db() as conn:
            records = [
                ("league-a", {"top_scores":[{"score":"1-0"}],
                 "distribution":[{"score":f"{h}-{a}","probability":100-h-a}
                    for h in range(3) for a in range(3)],
                 "outcomes":{"home_win":70,"draw":20,"away_win":10}}, 1, 0),
                ("league-b", {"top_scores":[], "distribution":[], "outcomes":{}}, 0, 0)
            ]
            for league, prediction, hg, ag in records:
                conn.execute("""
                    INSERT INTO predictions (
                        fixture_id,kickoff,league,home,away,prediction_json,
                        created_at,home_goals,away_goals,settled
                    ) VALUES (?,?,?,?,?,?,?,?,?,1)
                """, (league, "2026-12-01T12:00:00Z", league, "Home", "Away",
                      json.dumps(prediction), "2026-12-01T10:00:00Z", hg, ag))
        result = app.performance_by_competition()
        self.assertEqual(result["count"], 2)
        by_league = {x["league"]: x for x in result["competitions"]}
        self.assertEqual(by_league["league-a"]["top1_accuracy"], 100.0)
        self.assertEqual(by_league["league-a"]["outcome_accuracy"], 100.0)
        self.assertEqual(by_league["league-b"]["top1_evaluated"], 0)
        self.assertIsNone(by_league["league-b"]["top1_accuracy"])

    def test_probability_calibration_groups_predictions_and_actual_rates(self):
        with app.db() as conn:
            predictions = [
                ("cal-home", {"outcomes":{"home_win":80,"draw":10,"away_win":10}}, 2, 0),
                ("cal-draw", {"outcomes":{"home_win":60,"draw":30,"away_win":10}}, 1, 1),
                ("cal-away", {"outcomes":{"home_win":10,"draw":20,"away_win":70}}, 0, 2),
                ("cal-invalid", {"outcomes":{"home_win":"bad","draw":0,"away_win":0}}, 0, 0)
            ]
            for fixture, prediction, hg, ag in predictions:
                conn.execute("""
                    INSERT INTO predictions (fixture_id,kickoff,league,home,away,prediction_json,
                        created_at,home_goals,away_goals,settled)
                    VALUES (?,?,?,?,?,?,?,?,?,1)
                """, (fixture, "2026-12-01T12:00:00Z", "calibration.league",
                      "Home", "Away", json.dumps(prediction),
                      "2026-12-01T10:00:00Z", hg, ag))
        result = app.performance_calibration()
        self.assertEqual(result["matches_settled"], 4)
        self.assertEqual(result["predictions_with_valid_1x2"], 3)
        home_bucket = next(x for x in result["outcomes"]["home_win"] if x["range"] == "80-90%")
        self.assertEqual(home_bucket["count"], 1)
        self.assertEqual(home_bucket["observed_rate"], 100.0)
        draw_bucket = next(x for x in result["outcomes"]["draw"] if x["range"] == "30-40%")
        self.assertEqual(draw_bucket["observed_rate"], 100.0)
        away_bucket = next(x for x in result["outcomes"]["away_win"] if x["range"] == "70-80%")
        self.assertEqual(away_bucket["observed_rate"], 100.0)

    def test_monthly_performance_groups_results_and_keeps_separate_denominators(self):
        with app.db() as conn:
            records = [
                ("month-a", "2026-10-02T12:00:00Z", {"top_scores":[{"score":"2-0"}],
                 "distribution":[{"score":f"{h}-{a}","probability":100-h-a}
                    for h in range(3) for a in range(3)],
                 "outcomes":{"home_win":70,"draw":20,"away_win":10}}, 2, 0),
                ("month-b", "2026-10-03T12:00:00Z", {"top_scores":[], "distribution":[], "outcomes":{}}, 1, 1),
                ("month-c", "2026-11-02T12:00:00Z", {"top_scores":[{"score":"0-1"}],
                 "distribution":[{"score":f"{h}-{a}","probability":100-h-a}
                    for h in range(3) for a in range(3)],
                 "outcomes":{"home_win":10,"draw":20,"away_win":70}}, 0, 1)
            ]
            for fixture, kickoff, prediction, hg, ag in records:
                conn.execute("""
                    INSERT INTO predictions (fixture_id,kickoff,league,home,away,prediction_json,
                        created_at,home_goals,away_goals,settled)
                    VALUES (?,?,?,?,?,?,?,?,?,1)
                """, (fixture, kickoff, "monthly.league", "Home", "Away",
                      json.dumps(prediction), "2026-12-01T10:00:00Z", hg, ag))
        result = app.performance_monthly()
        self.assertEqual(result["count"], 2)
        october, november = result["months"]
        self.assertEqual(october["month"], "2026-10")
        self.assertEqual(october["matches_settled"], 2)
        self.assertEqual(october["top1_evaluated"], 1)
        self.assertEqual(october["top1_accuracy"], 100.0)
        self.assertEqual(november["month"], "2026-11")
        self.assertEqual(november["outcome_accuracy"], 100.0)


if __name__ == "__main__":
    unittest.main()
