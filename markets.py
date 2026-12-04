"""Marchés calculés depuis la distribution de scores ELVYS.

Les marchés non calculables sans données dédiées sont explicitement exclus.
Les valeurs sont des probabilités de modèle, jamais des cotes ni garanties.
"""
import math
from typing import Dict, List


def _pct(value: float) -> float:
    if not math.isfinite(value):
        return 0.0
    return round(max(0.0, min(100.0, value)), 2)


def _probability_rows(distribution: List[dict]):
    if not isinstance(distribution, list) or not distribution:
        return []
    rows = []
    for item in distribution:
        try:
            home = int(item["home_goals"])
            away = int(item["away_goals"])
            probability = float(item.get("probability", 0))
        except (KeyError, TypeError, ValueError):
            continue
        if home < 0 or away < 0 or not math.isfinite(probability) or probability < 0:
            continue
        rows.append((home, away, probability))
    total = sum(p for _, _, p in rows)
    if total <= 0:
        return []
    return [(h, a, p / total * 100.0) for h, a, p in rows]


def derive_markets(distribution: List[dict]) -> dict:
    """Construit les marchés dont les probabilités découlent des scores FT."""
    rows = _probability_rows(distribution)
    unavailable = ["HT/FT", "Buteurs", "Cartons", "Corners"]
    data_quality = {
        "injuries": "unknown",
        "suspensions": "unknown",
        "probable_lineups": "unknown",
        "pitch": "unknown",
        "weather": "unknown",
        "motivation": "not_in_dataset",
        "travel_and_fatigue": "not_in_dataset",
        "referee": "not_in_dataset"
    }
    if not rows:
        return {
            "available": {},
            "unavailable": unavailable,
            "data_quality": data_quality,
            "method_note": "Distribution de scores indisponible ou invalide."
        }

    home = sum(p for h, a, p in rows if h > a)
    draw = sum(p for h, a, p in rows if h == a)
    away = sum(p for h, a, p in rows if h < a)

    # Corrige uniquement l'écart d'arrondi afin que 1X2 fasse exactement 100%.
    one = _pct(home)
    cross = _pct(draw)
    two = _pct(100.0 - one - cross)

    btts_yes = sum(p for h, a, p in rows if h > 0 and a > 0)
    totals = {}
    for line in (0.5, 1.5, 2.5, 3.5, 4.5):
        over = sum(p for h, a, p in rows if h + a > line)
        over_pct = _pct(over)
        totals[str(line)] = {
            "over": over_pct,
            "under": _pct(100.0 - over_pct)
        }

    double_chance = {
        "1X": _pct(one + cross),
        "X2": _pct(cross + two),
        "12": _pct(one + two)
    }

    handicap = {}
    for goal_handicap in (-2, -1, 1, 2):
        h_adj = sum(p for h, a, p in rows if h + goal_handicap > a)
        draw_adj = sum(p for h, a, p in rows if h + goal_handicap == a)
        h_pct = _pct(h_adj)
        draw_pct = _pct(draw_adj)
        handicap[f"home_{goal_handicap:+d}"] = {
            "home": h_pct,
            "draw": draw_pct,
            "away": _pct(100.0 - h_pct - draw_pct)
        }

    return {
        "available": {
            "1x2": {"1": one, "X": cross, "2": two},
            "double_chance": double_chance,
            "btts": {
                "yes": _pct(btts_yes),
                "no": _pct(100.0 - _pct(btts_yes))
            },
            "over_under": totals,
            "european_handicap": handicap
        },
        "unavailable": unavailable,
        "data_quality": data_quality,
        "sources": {
            "1x2": "score_distribution",
            "double_chance": "score_distribution",
            "btts": "score_distribution",
            "over_under": "score_distribution",
            "european_handicap": "score_distribution",
            "ht_ft": "historical_half_time_samples",
            "cards": "historical_card_samples",
            "corners": "historical_corner_samples"
        },
        "consistency": {
            "core_markets_share_score_distribution": True,
            "independent_historical_markets": ["ht_ft", "cards", "corners"],
            "probability_unit": "percent",
            "rounding_decimals": 2
        },
        "method_note": (
            "1X2, double chance, BTTS, over/under et handicap européen "
            "sont agrégés depuis une seule distribution de scores FT. "
            "HT/FT, cartons et corners sont des estimations historiques "
            "distinctes et ne doivent pas être interprétés comme des "
            "conséquences mathématiques du score exact."
        )
    }
