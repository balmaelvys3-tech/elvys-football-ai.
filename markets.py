"""Marchés dérivés des probabilités de score ELVYS.

Ces marchés sont des calculs du modèle de buts attendus, pas des cotes.
Les marchés exigeant des données dédiées restent explicitement indisponibles.
"""
from typing import Dict, List


def _pct(value: float) -> float:
    return round(max(0.0, min(100.0, value)), 2)


def derive_markets(distribution: List[dict]) -> dict:
    """Construit des marchés cohérents à partir de la distribution FT 0..8."""
    if not distribution:
        return {
            "available": {},
            "unavailable": ["HT/FT", "Buteurs", "Cartons", "Corners"],
            "data_quality": {
                "injuries": "unknown",
                "suspensions": "unknown",
                "probable_lineups": "unknown",
                "pitch": "unknown",
                "weather": "unknown",
                "motivation": "not_in_dataset"
            }
        }

    total = sum(max(0.0, float(x.get("probability", 0))) for x in distribution)
    if total <= 0:
        raise ValueError("Distribution de scores invalide.")

    rows = [
        (int(x["home_goals"]), int(x["away_goals"]),
         max(0.0, float(x.get("probability", 0))) / total * 100.0)
        for x in distribution
    ]

    home = sum(p for h, a, p in rows if h > a)
    draw = sum(p for h, a, p in rows if h == a)
    away = sum(p for h, a, p in rows if h < a)
    btts_yes = sum(p for h, a, p in rows if h > 0 and a > 0)
    btts_no = 100.0 - btts_yes

    totals = {}
    for line in (1.5, 2.5, 3.5):
        over = sum(p for h, a, p in rows if h + a > line)
        totals[str(line)] = {
            "over": _pct(over),
            "under": _pct(100.0 - over)
        }

    # Double chance calculée depuis les mêmes probabilités 1X2.
    double_chance = {
        "1X": _pct(home + draw),
        "X2": _pct(draw + away),
        "12": _pct(home + away)
    }

    # Handicaps européens à trois issues, exprimés après ajout du handicap.
    handicap = {}
    for goal_handicap in (-1, 1):
        h_adj = sum(p for h, a, p in rows if h + goal_handicap > a)
        draw_adj = sum(p for h, a, p in rows if h + goal_handicap == a)
        a_adj = 100.0 - h_adj - draw_adj
        handicap[f"home_{goal_handicap:+d}"] = {
            "home": _pct(h_adj), "draw": _pct(draw_adj), "away": _pct(a_adj)
        }

    return {
        "available": {
            "1x2": {"1": _pct(home), "X": _pct(draw), "2": _pct(away)},
            "double_chance": double_chance,
            "btts": {"yes": _pct(btts_yes), "no": _pct(btts_no)},
            "over_under": totals,
            "european_handicap": handicap
        },
        "unavailable": ["HT/FT", "Buteurs", "Cartons", "Corners"],
        "data_quality": {
            "injuries": "unknown",
            "suspensions": "unknown",
            "probable_lineups": "unknown",
            "pitch": "unknown",
            "weather": "unknown",
            "motivation": "not_in_dataset"
        },
        "method_note": (
            "Marchés calculés à partir de la distribution de scores finaux "
            "Poisson-Dixon-Coles. Ce ne sont pas des observations indépendantes."
        )
    }
