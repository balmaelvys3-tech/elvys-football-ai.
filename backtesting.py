"""Walk-forward backtest: simulated predictions use only information before kickoff date.

This endpoint never writes predictions to the production history. Its results are
research metrics, not replacements for forecasts locked before kickoff.
"""
import math
from datetime import datetime
from fastapi import APIRouter, HTTPException, Query

from app import data_tree, fetch_many, league_from_path, valid_score, parse_date, make_prediction

router = APIRouter()
SCORE_PROBABILITY_FLOOR = 1e-6


def walk_forward_report(results, start_date, end_date, limit=200):
    try:
        start = datetime.strptime(start_date, "%Y-%m-%d").date()
        end = datetime.strptime(end_date, "%Y-%m-%d").date()
    except (TypeError, ValueError) as exc:
        raise ValueError("Dates attendues au format AAAA-MM-JJ.") from exc
    if end < start:
        raise ValueError("La date de fin doit être postérieure à la date de début.")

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
    truncated = matches_available > limit
    candidates = candidates[:limit]

    evaluated = []
    for day, row in candidates:
        league = row["_league"]
        home, away = row.get("home", ""), row.get("away", "")
        prediction = make_prediction(results, home, away, day.isoformat(), league)
        actual_h, actual_a = valid_score(row)
        actual_score = f"{actual_h}-{actual_a}"
        top = (prediction.get("top_scores") or [{}])[0].get("score")
        distribution = prediction.get("distribution") or []
        actual_probability = next(
            (float(item.get("probability", 0)) / 100 for item in distribution
             if item.get("score") == actual_score), None
        )
        ranked = sorted(distribution,
                        key=lambda item: float(item.get("probability", 0)),
                        reverse=True)
        outcomes = prediction.get("outcomes") or {}
        actual_key = ("home_win" if actual_h > actual_a else
                      "away_win" if actual_h < actual_a else "draw")
        probs = {
            "home_win": float(outcomes.get("home_win", 0)) / 100,
            "draw": float(outcomes.get("draw", 0)) / 100,
            "away_win": float(outcomes.get("away_win", 0)) / 100,
        }
        brier = sum((probs[key] - float(key == actual_key)) ** 2 for key in probs)
        evaluated.append({
            "date": day.isoformat(), "league": league, "home": home, "away": away,
            "actual_score": actual_score, "predicted_score": top,
            "exact_hit": top == actual_score,
            "top5_hit": actual_score in {item.get("score") for item in ranked[:5]},
            "actual_score_probability": round(actual_probability * 100, 3)
                if actual_probability is not None else None,
            "outcome_hit": max(probs, key=probs.get) == actual_key,
            "outcome_brier": brier,
            "outcome_probabilities": {key: round(value * 100, 2) for key, value in probs.items()},
        })

    n = len(evaluated)
    exact_hits = sum(item["exact_hit"] for item in evaluated)
    top5_hits = sum(item["top5_hit"] for item in evaluated)
    outcome_hits = sum(item["outcome_hit"] for item in evaluated)
    briers = [item["outcome_brier"] for item in evaluated]
    # Every evaluated match contributes to log loss. Scores outside the model's
    # displayed score grid receive a small probability floor, never disappear.
    score_probs = [
        (item["actual_score_probability"] / 100)
        if item["actual_score_probability"] is not None else 0.0
        for item in evaluated
    ]
    missing_score_probs = sum(
        item["actual_score_probability"] is None for item in evaluated
    )
    return {
        "mode": "SIMULATION_WALK_FORWARD",
        "is_historical_simulation": True,
        "does_not_modify_prediction_history": True,
        "period": {"start": start_date, "end": end_date},
        "matches_evaluated": n,
        "matches_available_in_period": matches_available,
        "truncated_at_limit": truncated,
        "metrics": {
            "exact_score_top1_hits": exact_hits,
            "exact_score_top1_rate": round(100 * exact_hits / n, 2) if n else None,
            "exact_score_top5_hits": top5_hits,
            "exact_score_top5_rate": round(100 * top5_hits / n, 2) if n else None,
            "one_x_two_hits": outcome_hits,
            "one_x_two_accuracy": round(100 * outcome_hits / n, 2) if n else None,
            "one_x_two_brier": round(sum(briers) / len(briers), 5) if briers else None,
            "exact_score_log_loss": round(
                -sum(math.log(max(SCORE_PROBABILITY_FLOOR, value))
                     for value in score_probs) / len(score_probs), 5
            ) if score_probs else None,
            "score_probability_samples": len(score_probs),
            "score_probability_missing": missing_score_probs,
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
        report = walk_forward_report(rows, start_date, end_date, limit)
        report["source_files_loaded"] = len(result_map)
        report["source_warnings"] = errors[:8]
        return report
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Backtest indisponible : " + str(exc)[:160]) from exc
