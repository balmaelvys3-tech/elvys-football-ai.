"""Walk-forward backtest: simulated predictions use only information before kickoff date.

This endpoint never writes predictions to the production history. Its results are
research metrics, not replacements for forecasts locked before kickoff.
"""
import math
from datetime import datetime
from fastapi import APIRouter, HTTPException, Query

from app import (data_tree, fetch_many, league_from_path, valid_score, parse_date, make_prediction, league_baseline, score_distribution)

router = APIRouter()
SCORE_PROBABILITY_FLOOR = 1e-6



def _distribution_metrics(distribution, actual_h, actual_a):
    actual_score = "{}-{}".format(actual_h, actual_a)
    ranked = sorted(distribution, key=lambda item: float(item.get("probability", 0)), reverse=True)
    exact_probability = next((float(item.get("probability", 0)) / 100 for item in distribution if item.get("score") == actual_score), None)
    outcomes = {
        "home_win": sum(float(x.get("probability", 0)) / 100 for x in distribution if x.get("home_goals", 0) > x.get("away_goals", 0)),
        "draw": sum(float(x.get("probability", 0)) / 100 for x in distribution if x.get("home_goals", 0) == x.get("away_goals", 0)),
        "away_win": sum(float(x.get("probability", 0)) / 100 for x in distribution if x.get("home_goals", 0) < x.get("away_goals", 0)),
    }
    actual_key = "home_win" if actual_h > actual_a else "away_win" if actual_h < actual_a else "draw"
    return {
        "predicted_score": ranked[0].get("score") if ranked else None,
        "exact_hit": bool(ranked and ranked[0].get("score") == actual_score),
        "top5_hit": actual_score in {x.get("score") for x in ranked[:5]},
        "actual_score_probability": exact_probability,
        "outcome_hit": max(outcomes, key=outcomes.get) == actual_key,
        "outcome_brier": sum((outcomes[k] - float(k == actual_key)) ** 2 for k in outcomes),
        "outcome_log_loss": -math.log(max(SCORE_PROBABILITY_FLOOR, outcomes[actual_key])),
        "outcome_probabilities": outcomes,
    }


def round_delta(current, baseline, key):
    a, b = current.get(key), baseline.get(key)
    return round(a - b, 5 if "brier" in key else 2) if a is not None and b is not None else None


def _aggregate_metrics(items):
    n = len(items)
    if not n:
        return {"matches": 0, "exact_score_top1_rate": None, "exact_score_top5_rate": None,
                "one_x_two_accuracy": None, "one_x_two_brier": None,
                "one_x_two_log_loss": None, "exact_score_log_loss": None, "score_probability_missing": 0, "score_probability_samples": 0}
    exact = sum(x["exact_hit"] for x in items)
    top5 = sum(x["top5_hit"] for x in items)
    outcome = sum(x["outcome_hit"] for x in items)
    return {
        "matches": n,
        "exact_score_top1_hits": exact,
        "exact_score_top1_rate": round(100 * exact / n, 2),
        "exact_score_top5_hits": top5,
        "exact_score_top5_rate": round(100 * top5 / n, 2),
        "one_x_two_hits": outcome,
        "one_x_two_accuracy": round(100 * outcome / n, 2),
        "one_x_two_brier": round(sum(x["outcome_brier"] for x in items) / n, 5),
        "one_x_two_log_loss": round(sum(x["outcome_log_loss"] for x in items) / n, 5),
        "exact_score_log_loss": round(-sum(math.log(max(SCORE_PROBABILITY_FLOOR, x["actual_score_probability"] or 0.0)) for x in items) / n, 5),
        "score_probability_missing": sum(x["actual_score_probability"] is None for x in items),
        "score_probability_samples": n,
    }


def walk_forward_report(results, start_date, end_date, limit=200, offset=0):
    try:
        start = datetime.strptime(start_date, "%Y-%m-%d").date()
        end = datetime.strptime(end_date, "%Y-%m-%d").date()
    except (TypeError, ValueError) as exc:
        raise ValueError("Dates attendues au format AAAA-MM-JJ.") from exc
    if end < start:
        raise ValueError("La date de fin doit être postérieure à la date de début.")
    if not isinstance(offset, int) or offset < 0:
        raise ValueError("offset doit être un entier positif ou nul.")

    candidates = []
    for row in results:
        day = parse_date(row)
        score = valid_score(row)
        if (day and start <= day <= end and score is not None
                and row.get("_league") and row.get("home") and row.get("away")):
            candidates.append((day, row))
    candidates.sort(key=lambda item: (item[0], item[1].get("_league", ""),
                                      item[1].get("home", ""), item[1].get("away", "")))
    matches_available = len(candidates)
    page_end = offset + limit
    truncated = matches_available > page_end
    candidates = candidates[offset:page_end]

    evaluated = []
    for day, row in candidates:
        league = row["_league"]
        home, away = row.get("home", ""), row.get("away", "")
        prediction = make_prediction(results, home, away, day.isoformat(), league)
        actual_h, actual_a = valid_score(row)

        actual_score = "{}-{}".format(actual_h, actual_a)
        distribution = prediction.get("distribution") or []
        current = _distribution_metrics(distribution, actual_h, actual_a)
        # Référence simple : moyennes buts de la ligue calculées avant le jour du match.
        baseline_home, baseline_away, baseline_sample = league_baseline(results, league, day.isoformat())
        baseline_distribution = score_distribution(baseline_home, baseline_away)
        baseline = _distribution_metrics(baseline_distribution, actual_h, actual_a)
        evaluated.append({
            "date": day.isoformat(), "league": league, "home": home, "away": away,
            "actual_score": actual_score,
            "predicted_score": current["predicted_score"],
            "exact_hit": current["exact_hit"], "top5_hit": current["top5_hit"],
            "actual_score_probability": round(current["actual_score_probability"] * 100, 3) if current["actual_score_probability"] is not None else None,
            "outcome_hit": current["outcome_hit"], "outcome_brier": current["outcome_brier"],
            "outcome_log_loss": current["outcome_log_loss"],
            "outcome_probabilities": {k: round(v * 100, 2) for k, v in current["outcome_probabilities"].items()},
            "baseline": {
                "league_matches_before_date": baseline_sample,
                "expected_goals": {"home": baseline_home, "away": baseline_away},
                "predicted_score": baseline["predicted_score"],
                "exact_hit": baseline["exact_hit"], "top5_hit": baseline["top5_hit"],
                "actual_score_probability": round(baseline["actual_score_probability"] * 100, 3) if baseline["actual_score_probability"] is not None else None,
                "outcome_hit": baseline["outcome_hit"], "outcome_brier": baseline["outcome_brier"],
                "outcome_log_loss": baseline["outcome_log_loss"],
            },
        })


    n = len(evaluated)
    predicted_score_counts = {}
    for item in evaluated:
        score = item["predicted_score"]
        if score:
            predicted_score_counts[score] = predicted_score_counts.get(score, 0) + 1
    score_frequency = [
        {"score": score, "count": count, "rate": round(100 * count / n, 2)}
        for score, count in sorted(predicted_score_counts.items(), key=lambda pair: (-pair[1], pair[0]))
    ]
    current_items = [{
        "exact_hit": x["exact_hit"], "top5_hit": x["top5_hit"],
        "outcome_hit": x["outcome_hit"], "outcome_brier": x["outcome_brier"],
        "outcome_log_loss": x["outcome_log_loss"],
        "actual_score_probability": x["actual_score_probability"] / 100 if x["actual_score_probability"] is not None else None,
    } for x in evaluated]
    baseline_items = [{
        "exact_hit": x["baseline"]["exact_hit"], "top5_hit": x["baseline"]["top5_hit"],
        "outcome_hit": x["baseline"]["outcome_hit"], "outcome_brier": x["baseline"]["outcome_brier"],
        "outcome_log_loss": x["baseline"]["outcome_log_loss"],
        "actual_score_probability": x["baseline"]["actual_score_probability"] / 100 if x["baseline"]["actual_score_probability"] is not None else None,
    } for x in evaluated]
    current_metrics = _aggregate_metrics(current_items)
    baseline_metrics = _aggregate_metrics(baseline_items)
    return {
        "mode": "SIMULATION_WALK_FORWARD",
        "is_historical_simulation": True,
        "does_not_modify_prediction_history": True,
        "period": {"start": start_date, "end": end_date},
        "matches_evaluated": n,
        "matches_available_in_period": matches_available,
        "offset": offset,
        "limit": limit,
        "matches_returned": n,
        "has_more": truncated,
        "next_offset": (offset + n) if truncated else None,
        "truncated_at_limit": truncated,
        "prediction_score_frequency": score_frequency,
        "prediction_score_frequency_scope": "current_page_only",
        "metrics": {
            **current_metrics,
            "current_model": current_metrics,
            "league_average_baseline": baseline_metrics,
            "comparison": {
                "one_x_two_brier_delta_current_minus_baseline": round_delta(current_metrics, baseline_metrics, "one_x_two_brier"),
                "one_x_two_log_loss_delta_current_minus_baseline": round_delta(current_metrics, baseline_metrics, "one_x_two_log_loss"),
                "one_x_two_accuracy_delta_percentage_points": round_delta(current_metrics, baseline_metrics, "one_x_two_accuracy"),
                "exact_top1_delta_percentage_points": round_delta(current_metrics, baseline_metrics, "exact_score_top1_rate"),
                "exact_top5_delta_percentage_points": round_delta(current_metrics, baseline_metrics, "exact_score_top5_rate"),
                "interpretation": "Brier négatif = modèle actuel meilleur ; taux positif = modèle actuel meilleur."
            },
        },
        "matches": evaluated,
        "warning": (
            "Simulation historique indépendante : elle ne reconstitue pas les pronostics réellement enregistrés avant match. "
            "Les résultats mesurent le modèle sur les données disponibles dans la période et ne garantissent pas les performances futures."
        ),
    }


@router.get("/api/backtest")
def backtest(
    start_date: str = Query(..., description="Date de début AAAA-MM-JJ"),
    end_date: str = Query(..., description="Date de fin AAAA-MM-JJ"),
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0, le=10000),
):
    try:
        _, result_paths = data_tree()
        result_map, errors = fetch_many(result_paths)
        rows = []
        for path, entries in result_map.items():
            league = league_from_path(path)
            for entry in entries:
                row = dict(entry)
                row["_league"] = league
                rows.append(row)
        report = walk_forward_report(rows, start_date, end_date, limit, offset)
        report["source_files_loaded"] = len(result_map)
        report["source_warnings"] = errors[:8]
        return report
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Backtest indisponible : " + str(exc)[:160]) from exc
