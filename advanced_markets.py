"""Marchés avancés estimés à partir des statistiques historiques Open Matchday.

Les colonnes sont souvent vides. Chaque marché impose donc un minimum
d'observations et reste indisponible si l'échantillon est insuffisant.
"""
import math
import unicodedata
from collections import Counter
from datetime import datetime


def _normalize(value):
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return " ".join(value.casefold().replace("&", "and").split())


def _invert(result):
    return {"1": "2", "X": "X", "2": "1"}[result]


def _int_or_none(row, key):
    try:
        value = int(row.get(key, ""))
        return value if value >= 0 else None
    except (TypeError, ValueError):
        return None


def _date_before(row, target_date):
    try:
        day = datetime.strptime((row.get("date") or "")[:10], "%Y-%m-%d").date()
        target = datetime.strptime(target_date[:10], "%Y-%m-%d").date()
        return day < target
    except ValueError:
        return False


def _team_role_history(results, team, role, target_date, league):
    team_key = _normalize(team)
    field = "home" if role == "home" else "away"
    selected = [
        row for row in results
        if row.get("_league") == league
        and _normalize(row.get(field)) == team_key
        and _date_before(row, target_date)
    ]
    selected.sort(key=lambda row: row.get("date", ""), reverse=True)
    return selected


def _poisson_over_under(mean_value, lines):
    if mean_value <= 0 or not math.isfinite(mean_value):
        return {}
    result = {}
    for line in lines:
        max_under = int(math.floor(line))
        p_under = sum(
            math.exp(-mean_value) * mean_value ** k / math.factorial(k)
            for k in range(max_under + 1)
        )
        under = round(max(0.0, min(100.0, p_under * 100.0)), 2)
        result[str(line)] = {"over": round(100.0 - under, 2), "under": under}
    return result


def _htft(results, home, away, target_date, league):
    home_rows = _team_role_history(results, home, "home", target_date, league)
    away_rows = _team_role_history(results, away, "away", target_date, league)

    def valid(row):
        return all(_int_or_none(row, key) is not None for key in (
            "ht_home", "ht_away", "ft_home", "ft_away"
        ))

    home_rows = [r for r in home_rows if valid(r)][:12]
    away_rows = [r for r in away_rows if valid(r)][:12]
    if len(home_rows) < 3 or len(away_rows) < 3:
        return None, {"home_samples": len(home_rows), "away_samples": len(away_rows)}

    counts = Counter()
    total = 0
    for row in home_rows:
        hh, ha = _int_or_none(row, "ht_home"), _int_or_none(row, "ht_away")
        fh, fa = _int_or_none(row, "ft_home"), _int_or_none(row, "ft_away")
        ht = "1" if hh > ha else "X" if hh == ha else "2"
        ft = "1" if fh > fa else "X" if fh == fa else "2"
        counts[f"{ht}/{ft}"] += 1
        total += 1

    for row in away_rows:
        hh, ha = _int_or_none(row, "ht_home"), _int_or_none(row, "ht_away")
        fh, fa = _int_or_none(row, "ft_home"), _int_or_none(row, "ft_away")
        ht = "1" if hh > ha else "X" if hh == ha else "2"
        ft = "1" if fh > fa else "X" if fh == fa else "2"
        counts[f"{_invert(ht)}/{_invert(ft)}"] += 1
        total += 1

    # Lissage léger pour éviter les zéros absolus avec un petit échantillon.
    outcomes = {}
    denominator = total + 9 * 0.5
    for ht in ("1", "X", "2"):
        for ft in ("1", "X", "2"):
            key = f"{ht}/{ft}"
            outcomes[key] = round((counts[key] + 0.5) / denominator * 100.0, 2)
    return outcomes, {"home_samples": len(home_rows), "away_samples": len(away_rows)}


def _count_market(results, home, away, target_date, league, metric):
    home_rows = _team_role_history(results, home, "home", target_date, league)
    away_rows = _team_role_history(results, away, "away", target_date, league)
    home_values, away_values = [], []

    for row in home_rows:
        value = metric(row, "home")
        if value is not None:
            home_values.append(value)
        if len(home_values) >= 12:
            break

    for row in away_rows:
        value = metric(row, "away")
        if value is not None:
            away_values.append(value)
        if len(away_values) >= 12:
            break

    if len(home_values) < 2 or len(away_values) < 2:
        return None, {"home_samples": len(home_values), "away_samples": len(away_values)}

    # Moyenne des deux perspectives pour ne pas doubler le poids d'une équipe.
    expected_home = sum(home_values) / len(home_values)
    expected_away = sum(away_values) / len(away_values)
    expected_total = (expected_home + expected_away) / 2.0
    return {
        "home_context_average": round(expected_home, 2),
        "away_context_average": round(expected_away, 2),
        "expected_total": round(expected_total, 2)
    }, {"home_samples": len(home_values), "away_samples": len(away_values)}


def derive_advanced_markets(results, home, away, target_date, league):
    available = {}
    unavailable = []
    samples = {}

    htft, htft_samples = _htft(results, home, away, target_date, league)
    samples["ht_ft"] = htft_samples
    if htft is None:
        unavailable.append("HT/FT")
    else:
        available["ht_ft"] = htft

    def card_total(row, side):
        yellow = _int_or_none(row, f"{side}_yellow")
        red = _int_or_none(row, f"{side}_red")
        if yellow is None or red is None:
            return None
        return yellow + red

    cards, card_samples = _count_market(
        results, home, away, target_date, league,
        lambda row, side: (
            (card_total(row, "home") + card_total(row, "away"))
            if card_total(row, "home") is not None
            and card_total(row, "away") is not None else None
        )
    )
    samples["cards"] = card_samples
    if cards is None:
        unavailable.append("Cartons")
    else:
        available["cards"] = {
            **cards,
            "over_under": _poisson_over_under(cards["expected_total"], (2.5, 3.5, 4.5, 5.5))
        }

    corners, corner_samples = _count_market(
        results, home, away, target_date, league,
        lambda row, side: (
            (_int_or_none(row, "home_corners") + _int_or_none(row, "away_corners"))
            if _int_or_none(row, "home_corners") is not None
            and _int_or_none(row, "away_corners") is not None else None
        )
    )
    samples["corners"] = corner_samples
    if corners is None:
        unavailable.append("Corners")
    else:
        available["corners"] = {
            **corners,
            "over_under": _poisson_over_under(corners["expected_total"], (7.5, 8.5, 9.5, 10.5, 11.5))
        }

    return {
        "available": available,
        "unavailable": unavailable,
        "samples": samples,
        "method_note": (
            "HT/FT est basé sur les scores de mi-temps historiques disponibles. "
            "Cartons et corners sont estimés par une loi de Poisson ajustée "
            "aux moyennes domicile/extérieur observées. Couverture variable."
        )
    }
