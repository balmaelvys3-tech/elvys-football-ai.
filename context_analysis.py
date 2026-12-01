"""Prépare le contexte historique pré-match : classement, repos et H2H.

Les données restent limitées aux matchs de la même compétition disponibles
dans Open Matchday ; elles ne prétendent pas couvrir les autres compétitions.
"""
import unicodedata
from datetime import datetime


def _norm(value):
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return " ".join(value.casefold().replace("&", "and").split())


def _score(row):
    try:
        home, away = int(row.get("ft_home", "")), int(row.get("ft_away", ""))
        if home < 0 or away < 0:
            return None
        return home, away
    except (TypeError, ValueError):
        return None


def _day(value):
    try:
        return datetime.strptime((value or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def derive_match_context(results, home, away, target_date, league):
    target = _day(target_date)
    if not target:
        return {"standings": None, "rest_and_schedule": {}, "head_to_head": {"matches_available": 0, "last_results": []}}

    rows = []
    for row in results:
        if row.get("_league") != league:
            continue
        day = _day(row.get("date"))
        score = _score(row)
        if day and day < target and score is not None:
            rows.append((day, row, score))

    table = {}
    team_matches = {_norm(home): [], _norm(away): []}
    h2h = []
    home_key, away_key = _norm(home), _norm(away)

    for day, row, (hg, ag) in rows:
        hkey, akey = _norm(row.get("home")), _norm(row.get("away"))
        if not hkey or not akey:
            continue

        for key in (hkey, akey):
            table.setdefault(key, {"played": 0, "points": 0, "gf": 0, "ga": 0})

        th, ta = table[hkey], table[akey]
        th["played"] += 1
        ta["played"] += 1
        th["gf"] += hg
        th["ga"] += ag
        ta["gf"] += ag
        ta["ga"] += hg

        if hg > ag:
            th["points"] += 3
        elif hg < ag:
            ta["points"] += 3
        else:
            th["points"] += 1
            ta["points"] += 1

        if hkey == home_key or akey == home_key:
            team_matches[home_key].append(day)
        if hkey == away_key or akey == away_key:
            team_matches[away_key].append(day)

        if {hkey, akey} == {home_key, away_key}:
            # Score toujours exprimé dans l'ordre de l'affiche à venir.
            if hkey == home_key:
                score_home, score_away = hg, ag
            else:
                score_home, score_away = ag, hg
            h2h.append({
                "date": day.isoformat(),
                "score": f"{score_home}-{score_away}",
                "result": "1" if score_home > score_away else "X" if score_home == score_away else "2"
            })

    ordered = sorted(
        table.items(),
        key=lambda item: (
            -item[1]["points"],
            -(item[1]["gf"] - item[1]["ga"]),
            -item[1]["gf"],
            item[0]
        )
    )
    positions = {key: index + 1 for index, (key, _) in enumerate(ordered)}

    def team_table(team):
        key = _norm(team)
        item = table.get(key)
        if not item:
            return None
        return {
            "position": positions.get(key),
            "played": item["played"],
            "points": item["points"],
            "goal_difference": item["gf"] - item["ga"],
            "goals_for": item["gf"],
            "goals_against": item["ga"]
        }

    standings = None
    home_table, away_table = team_table(home), team_table(away)
    if home_table and away_table:
        standings = {
            "home": home_table,
            "away": away_table,
            "points_difference": home_table["points"] - away_table["points"],
            "teams_in_table": len(table),
            "note": "Classement calculé depuis les résultats connus de cette compétition uniquement."
        }

    def rest(team):
        dates = sorted(set(team_matches[_norm(team)]))
        if not dates:
            return {"days_since_last_recorded_match": None, "matches_last_14_days": 0}
        return {
            "days_since_last_recorded_match": (target - dates[-1]).days,
            "matches_last_14_days": sum(1 for day in dates if 0 <= (target - day).days <= 14)
        }

    h2h.sort(key=lambda item: item["date"], reverse=True)
    return {
        "standings": standings,
        "rest_and_schedule": {
            "home": rest(home),
            "away": rest(away),
            "coverage_note": "Repos calculé uniquement avec les résultats de cette compétition ; les coupes et matchs amicaux peuvent manquer."
        },
        "head_to_head": {
            "matches_available": len(h2h),
            "last_results": h2h[:5]
        }
    }
