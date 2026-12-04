import os
import csv
import io
import json
import math
import time
import hashlib
import sqlite3
import logging
import re
import unicodedata
import threading
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional

import requests
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from markets import derive_markets
from advanced_markets import derive_advanced_markets
from context_analysis import derive_match_context
from weather_context import derive_weather_context

APP_TITLE = "ELVYS FOOTBALL AI"
APP_VERSION = "5.0.0"
DATA_REPO = "oladeeayo/open-matchday"
DATA_BRANCH = "master"
SEASON_CODE = os.getenv("OPEN_MATCHDAY_SEASON", "2627")
DEFAULT_DB_PATH = "elvys_football_ai.db"
DB_PATH = os.getenv("DATABASE_PATH", DEFAULT_DB_PATH)
CONFIGURED_DB_PATH = DB_PATH
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
HISTORY_MATCHES = max(5, min(20, int(os.getenv("HISTORY_MATCHES", "12"))))
# Expanded score grid and bounded controls for controlled walk-forward experiments.
MAX_GOALS = max(8, min(12, int(os.getenv("MAX_GOALS", "10"))))
CACHE_SECONDS = max(300, int(os.getenv("CACHE_SECONDS", "21600")))
REQUEST_TIMEOUT = 25
MAX_WORKERS = max(4, min(16, int(os.getenv("DOWNLOAD_WORKERS", "12"))))
ELO_INITIAL = 1500.0
ELO_K = max(8.0, min(40.0, float(os.getenv("ELO_K", "22"))))
HOME_ELO_ADVANTAGE = max(0.0, min(100.0, float(os.getenv("HOME_ELO_ADVANTAGE", "55"))))
RECENCY_HALF_LIFE_DAYS = max(30.0, min(180.0, float(os.getenv("RECENCY_HALF_LIFE_DAYS", "75"))))
DIXON_COLES_RHO = max(-0.15, min(0.05, float(os.getenv("DIXON_COLES_RHO", "-0.055"))))
ELO_CONFIDENCE_MATCHES = max(3, min(20, int(os.getenv("ELO_CONFIDENCE_MATCHES", "10"))))
BAYESIAN_PRIOR_MATCHES = max(3.0, min(15.0, float(os.getenv("BAYESIAN_PRIOR_MATCHES", "6"))))

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("elvys")

app = FastAPI(title=APP_TITLE, version=APP_VERSION)
app.mount("/static", StaticFiles(directory="static"), name="static")

_cache = {}
_cache_lock = threading.Lock()
_db_lock = threading.Lock()


def cached_get(url: str) -> bytes:
    now = time.time()
    with _cache_lock:
        item = _cache.get(url)
        if item and now - item[0] < CACHE_SECONDS:
            return item[1]

    response = requests.get(
        url,
        timeout=REQUEST_TIMEOUT,
        headers={"User-Agent": "ELVYS-FOOTBALL-AI/5.0 (personal non-commercial project)"}
    )
    response.raise_for_status()
    content = response.content

    with _cache_lock:
        _cache[url] = (time.time(), content)
    return content


class HybridRow(dict):
    """Ligne compatible avec sqlite3.Row : accès par nom et par index."""
    def __getitem__(self, key):
        if isinstance(key, int):
            return tuple(self.values())[key]
        return super().__getitem__(key)


class PostgresCursor:
    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, query, params=()):
        sql = query
        ignore_insert = bool(re.match(
            r"\s*INSERT\s+OR\s+IGNORE\s+INTO\s+predictions\b",
            sql, flags=re.IGNORECASE
        ))
        replace_settlement = bool(re.match(
            r"\s*INSERT\s+OR\s+REPLACE\s+INTO\s+prediction_settlements\b",
            sql, flags=re.IGNORECASE
        ))
        sql = re.sub(
            r"^(\s*INSERT)\s+OR\s+IGNORE(\s+INTO\s+predictions\b)",
            r"\1\2", sql, flags=re.IGNORECASE
        )
        sql = re.sub(
            r"^(\s*INSERT)\s+OR\s+REPLACE(\s+INTO\s+prediction_settlements\b)",
            r"\1\2", sql, flags=re.IGNORECASE
        )
        sql = sql.replace("?", "%s")
        if ignore_insert:
            sql = sql.rstrip().rstrip(";") + " ON CONFLICT (fixture_id) DO NOTHING"
        elif replace_settlement:
            sql = (
                sql.rstrip().rstrip(";")
                + " ON CONFLICT (fixture_id) DO UPDATE SET "
                  "result_json=EXCLUDED.result_json, settled_at=EXCLUDED.settled_at"
            )
        self._cursor.execute(sql, params)
        return self

    def _row(self, row):
        if row is None:
            return None
        names = [column[0] for column in self._cursor.description]
        return HybridRow(zip(names, row))

    def fetchone(self):
        return self._row(self._cursor.fetchone())

    def fetchall(self):
        return [self._row(row) for row in self._cursor.fetchall()]

    @property
    def rowcount(self):
        return self._cursor.rowcount


class PostgresConnection:
    """Adaptateur minimal pour conserver les appels SQL SQLite existants."""
    def __init__(self, connection):
        self._connection = connection

    def execute(self, query, params=()):
        cursor = PostgresCursor(self._connection.cursor())
        return cursor.execute(query, params)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            if exc_type is None:
                self._connection.commit()
            else:
                self._connection.rollback()
        finally:
            self._connection.close()
        return False


def db():
    # DATABASE_URL est prioritaire en production. Les tests peuvent forcer
    # SQLite en remplaçant DB_PATH par un chemin temporaire.
    if DATABASE_URL and DB_PATH == CONFIGURED_DB_PATH:
        try:
            import psycopg2
        except ImportError as exc:
            raise RuntimeError(
                "Le pilote PostgreSQL est absent. Vérifiez requirements.txt."
            ) from exc
        connection = psycopg2.connect(
            DATABASE_URL, connect_timeout=15, sslmode="require"
        )
        return PostgresConnection(connection)

    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def migrate_local_sqlite(conn):
    """Copie sans écrasement les anciennes données SQLite locales vers Neon."""
    if not os.path.isfile(DB_PATH):
        return
    try:
        source = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=5)
        source.row_factory = sqlite3.Row
        try:
            predictions = source.execute("SELECT * FROM predictions").fetchall()
            try:
                settlements = source.execute(
                    "SELECT * FROM prediction_settlements"
                ).fetchall()
            except sqlite3.OperationalError:
                # Les anciennes versions pouvaient ne pas encore avoir cette table.
                settlements = []
        finally:
            source.close()

        for row in predictions:
            conn.execute("""
                INSERT INTO predictions (
                    fixture_id,kickoff,league,home,away,prediction_json,
                    created_at,home_goals,away_goals,settled
                ) VALUES (?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT (fixture_id) DO NOTHING
            """, tuple(row[key] for key in (
                "fixture_id","kickoff","league","home","away","prediction_json",
                "created_at","home_goals","away_goals","settled"
            )))
        for row in settlements:
            conn.execute("""
                INSERT INTO prediction_settlements (
                    fixture_id,result_json,settled_at
                ) VALUES (?,?,?)
                ON CONFLICT (fixture_id) DO NOTHING
            """, tuple(row[key] for key in (
                "fixture_id","result_json","settled_at"
            )))
        if predictions or settlements:
            log.info(
                "Migration SQLite vers PostgreSQL terminée : %s pronostics, %s règlements.",
                len(predictions), len(settlements)
            )
    except (sqlite3.Error, OSError, KeyError) as exc:
        log.warning("Migration SQLite locale ignorée ou incomplète : %s", exc)


def init_db():
    with _db_lock, db() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS predictions (
            fixture_id TEXT PRIMARY KEY,
            kickoff TEXT NOT NULL,
            league TEXT,
            home TEXT,
            away TEXT,
            prediction_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            home_goals INTEGER,
            away_goals INTEGER,
            settled INTEGER DEFAULT 0
        )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_predictions_kickoff ON predictions(kickoff)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_predictions_settled ON predictions(settled)"
        )
        conn.execute("""
        CREATE TABLE IF NOT EXISTS prediction_settlements (
            fixture_id TEXT PRIMARY KEY,
            result_json TEXT NOT NULL,
            settled_at TEXT NOT NULL
        )
        """)
        if DATABASE_URL and DB_PATH == CONFIGURED_DB_PATH:
            migrate_local_sqlite(conn)


init_db()


def normalize_name(value):
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(c for c in value if not unicodedata.combining(c))
    return " ".join(value.casefold().replace("&", "and").split())


def canonical_team_name(value):
    """Normalise quelques alias sûrs et les abréviations de noms d'équipes."""
    tokens = re.findall(r"[a-z0-9]+", normalize_name(value))
    name = " ".join(tokens)
    aliases = {
        "g a eagles": "go ahead eagles",
        "ga eagles": "go ahead eagles",
        "go ahead eagles": "go ahead eagles",
        "top oss": "oss",
        "oss": "oss",
        # Alias explicite et non ambigu pour le Deportivo de La Corogne.
        # Le nom générique "Deportivo" reste volontairement distinct.
        "dep a coruna": "deportivo la coruna",
        "deportivo de la coruna": "deportivo la coruna",
        "deportivo la coruna": "deportivo la coruna",
    }
    return aliases.get(name, name)


def teams_match(first, second):
    """Compare deux noms sans confondre des clubs partageant un mot courant."""
    a = canonical_team_name(first)
    b = canonical_team_name(second)
    if not a or not b:
        return False
    if a == b:
        return True
    left, right = a.split(), b.split()
    if len(left) != len(right):
        return False
    return all(
        x == y or (len(x) == 1 and y.startswith(x)) or (len(y) == 1 and x.startswith(y))
        for x, y in zip(left, right)
    )


def same_fixture_identity(league_a, date_a, home_a, away_a,
                          league_b, date_b, home_b, away_b):
    return (
        str(league_a or "") == str(league_b or "")
        and str(date_a or "")[:10] == str(date_b or "")[:10]
        and teams_match(home_a, home_b)
        and teams_match(away_a, away_b)
    )


def data_tree():
    url = (
        f"https://raw.githubusercontent.com/"
        f"{DATA_REPO}/{DATA_BRANCH}/build_summary.json"
    )
    payload = json.loads(cached_get(url).decode("utf-8"))
    fixtures, results = [], []

    for item in payload.get("leagues", []):
        folder = item.get("folder")
        if not folder:
            continue
        fixtures.append(f"{folder}/fixtures_{SEASON_CODE}.csv")
        results.append(f"{folder}/results_{SEASON_CODE}.csv")

    if not fixtures and not results:
        raise RuntimeError(f"Aucune compétition trouvée pour la saison {SEASON_CODE}.")
    return sorted(fixtures), sorted(results)


def csv_rows(path):
    url = f"https://raw.githubusercontent.com/{DATA_REPO}/{DATA_BRANCH}/{path}"
    raw = cached_get(url)
    text = raw.decode("utf-8-sig", errors="replace")
    return list(csv.DictReader(io.StringIO(text)))


def fetch_many(paths):
    output, errors = {}, []
    if not paths:
        return output, errors

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {pool.submit(csv_rows, path): path for path in paths}
        for future in as_completed(futures):
            path = futures[future]
            try:
                output[path] = future.result()
            except Exception as exc:
                errors.append(f"{path}: {str(exc)[:120]}")
                log.warning("CSV indisponible %s: %s", path, exc)
    return output, errors


def league_from_path(path):
    parts = path.split("/")
    return parts[1] if len(parts) > 1 else "unknown"


def valid_score(row):
    try:
        hg = int(row.get("ft_home", ""))
        ag = int(row.get("ft_away", ""))
        if hg < 0 or ag < 0:
            return None
        return hg, ag
    except (TypeError, ValueError):
        return None


def parse_date(row):
    try:
        return datetime.strptime((row.get("date") or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def fixture_time_key(row):
    """Normalise l'heure de coup d'envoi en HH:MM ; None si inconnue."""
    value = str(row.get("time") or "").strip()
    if not value:
        return None
    try:
        if "T" in value:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        else:
            parsed = datetime.strptime(value[:8], "%H:%M:%S") if len(value) >= 8 else datetime.strptime(value[:5], "%H:%M")
        return parsed.strftime("%H:%M")
    except ValueError:
        return None


def fixture_kickoff_info(match_date, row):
    """Retourne l'horodatage de stockage et indique si l'heure est réelle."""
    time_key = fixture_time_key(row)
    if time_key:
        # Open Matchday documente les heures en convention fixe CET-1 (UTC+1).
        return f"{match_date}T{time_key}:00+01:00", True
    # La base exige un kickoff non nul : midi sert uniquement de clé technique.
    # Cette valeur ne doit jamais être affichée ni utilisée pour filtrer le match.
    return f"{match_date}T12:00:00+01:00", False


def detect_schedule_conflicts(fixtures):
    """
    Repère une équipe présente dans plusieurs rencontres le même jour
    et à la même heure. Retourne les groupes suspects et les index à bloquer.
    """
    appearances = {}
    for index, row in enumerate(fixtures):
        day = (row.get("date") or "")[:10]
        kickoff = fixture_time_key(row)
        if not day or not kickoff:
            continue
        league = row.get("_league") or row.get("league") or "unknown"
        home = (row.get("home") or "").strip()
        away = (row.get("away") or "").strip()
        for team in {canonical_team_name(home), canonical_team_name(away)} - {""}:
            appearances.setdefault((day, kickoff, team), []).append({
                "index": index, "league": league,
                "home": home, "away": away
            })

    conflicts = []
    blocked_indexes = set()
    for (day, kickoff, team), entries in sorted(appearances.items()):
        if len(entries) < 2:
            continue
        blocked_indexes.update(item["index"] for item in entries)
        conflicts.append({
            "date": day,
            "time": kickoff,
            "team": entries[0]["home"] if canonical_team_name(entries[0]["home"]) == team else (
                entries[0]["away"] if canonical_team_name(entries[0]["away"]) == team else team
            ),
            "fixtures": [
                {"league": item["league"], "home": item["home"], "away": item["away"]}
                for item in entries
            ]
        })
    return conflicts, blocked_indexes


def weighted_mean(values, default):
    if not values:
        return default
    denominator = sum(weight for _, weight in values)
    if denominator <= 0:
        return default
    return sum(value * weight for value, weight in values) / denominator


def recency_weight(match_date, target_date):
    age = max(0, (target_date - match_date).days)
    return math.exp(-math.log(2) * age / RECENCY_HALF_LIFE_DAYS)


def team_history(results, team, before_date, league):
    # Utilise les mêmes alias sûrs que l'identification des rencontres
    # afin de ne pas perdre l'historique d'un club selon la variante du nom.
    key = canonical_team_name(team)
    history = []
    try:
        target_date = datetime.strptime(before_date[:10], "%Y-%m-%d").date()
    except ValueError:
        target_date = datetime.now(timezone.utc).date()

    for row in results:
        if row.get("_league") != league:
            continue
        match_day = parse_date(row)
        if not match_day or match_day >= target_date:
            continue

        home_key = canonical_team_name(row.get("home"))
        away_key = canonical_team_name(row.get("away"))
        if key not in (home_key, away_key):
            continue

        score = valid_score(row)
        if score is None:
            continue

        hg, ag = score
        is_home = home_key == key
        opponent = row.get("away") if is_home else row.get("home")
        history.append({
            "date": match_day,
            "is_home": is_home,
            "scored": hg if is_home else ag,
            "conceded": ag if is_home else hg,
            "opponent": opponent,
            "home_team": row.get("home"),
            "away_team": row.get("away"),
            "home_goals": hg,
            "away_goals": ag
        })

    history.sort(key=lambda x: x["date"], reverse=True)
    return history[:HISTORY_MATCHES]


def league_baseline(results, league, before_date):
    try:
        target_date = datetime.strptime(before_date[:10], "%Y-%m-%d").date()
    except ValueError:
        target_date = datetime.now(timezone.utc).date()

    home_goals, away_goals = [], []
    for row in results:
        if row.get("_league") != league:
            continue
        match_day = parse_date(row)
        score = valid_score(row)
        if not match_day or match_day >= target_date or score is None:
            continue
        home_goals.append(score[0])
        away_goals.append(score[1])

    # Shrink league estimates toward broad football defaults when sample is small.
    n = len(home_goals)
    prior_weight = max(0.0, 8.0 - n) / 8.0
    home_avg = mean(home_goals, 1.45) if home_goals else 1.45
    away_avg = mean(away_goals, 1.15) if away_goals else 1.15
    home_avg = (1 - prior_weight) * home_avg + prior_weight * 1.45
    away_avg = (1 - prior_weight) * away_avg + prior_weight * 1.15
    return max(0.65, min(2.2, home_avg)), max(0.55, min(1.9, away_avg)), n


def mean(values, default):
    return sum(values) / len(values) if values else default


def bayesian_shrink_rate(observed_rate, league_prior, sample_size, prior_matches=BAYESIAN_PRIOR_MATCHES):
    """Régression bayésienne simple (prior Gamma-Poisson) vers la moyenne de ligue."""
    n = max(0.0, float(sample_size))
    strength = max(0.1, float(prior_matches))
    if n == 0:
        return float(league_prior)
    return (float(observed_rate) * n + float(league_prior) * strength) / (n + strength)


def elo_ratings(results, league, before_date):
    """Ratings Elo calculés uniquement avec les résultats antérieurs au match."""
    try:
        target_date = datetime.strptime(before_date[:10], "%Y-%m-%d").date()
    except ValueError:
        target_date = datetime.now(timezone.utc).date()

    matches = []
    for row in results:
        if row.get("_league") != league:
            continue
        day = parse_date(row)
        score = valid_score(row)
        home = canonical_team_name(row.get("home"))
        away = canonical_team_name(row.get("away"))
        if day and day < target_date and score is not None and home and away:
            matches.append((day, home, away, score[0], score[1]))

    matches.sort(key=lambda x: x[0])
    ratings = {}
    for _, home, away, hg, ag in matches:
        rh = ratings.get(home, ELO_INITIAL)
        ra = ratings.get(away, ELO_INITIAL)
        expected_home = 1.0 / (1.0 + 10.0 ** (-(rh + HOME_ELO_ADVANTAGE - ra) / 400.0))
        if hg > ag:
            actual_home = 1.0
        elif hg == ag:
            actual_home = 0.5
        else:
            actual_home = 0.0
        goal_factor = min(1.6, 1.0 + 0.12 * abs(hg - ag))
        change = ELO_K * goal_factor * (actual_home - expected_home)
        ratings[home] = rh + change
        ratings[away] = ra - change
    return ratings, len(matches)


def estimate_rates(home_history, away_history, results, league, match_date, home, away):
    home_avg, away_avg, league_matches = league_baseline(results, league, match_date)
    ratings, elo_matches = elo_ratings(results, league, match_date)

    def weighted_stats(history, is_home):
        selected = [x for x in history if x["is_home"] == is_home]
        if len(selected) < 3:
            selected = history
        target = datetime.strptime(match_date[:10], "%Y-%m-%d").date()
        scored = []
        conceded = []
        for item in selected:
            weight = recency_weight(item["date"], target)
            scored.append((item["scored"], weight))
            conceded.append((item["conceded"], weight))
        return (
            weighted_mean(scored, home_avg if is_home else away_avg),
            weighted_mean(conceded, away_avg if is_home else home_avg),
            len(selected)
        )

    h_attack, h_conceded, hn = weighted_stats(home_history, True)
    a_attack, a_conceded, an = weighted_stats(away_history, False)

    # Partial pooling bayésien : les petites séries restent proches du niveau
    # moyen de la compétition ; les grands échantillons pèsent davantage.
    h_attack = bayesian_shrink_rate(h_attack, home_avg, hn)
    h_conceded = bayesian_shrink_rate(h_conceded, away_avg, hn)
    a_attack = bayesian_shrink_rate(a_attack, away_avg, an)
    a_conceded = bayesian_shrink_rate(a_conceded, home_avg, an)

    h_attack_strength = h_attack / max(0.5, home_avg)
    h_defence_strength = h_conceded / max(0.5, away_avg)
    a_attack_strength = a_attack / max(0.5, away_avg)
    a_defence_strength = a_conceded / max(0.5, home_avg)

    lambda_home = home_avg * h_attack_strength * a_defence_strength
    lambda_away = away_avg * a_attack_strength * h_defence_strength

    home_elo = ratings.get(normalize_name(home), ELO_INITIAL)
    away_elo = ratings.get(normalize_name(away), ELO_INITIAL)
    elo_difference = max(-250.0, min(250.0, home_elo - away_elo))
    elo_factor = 10.0 ** (elo_difference / 400.0)
    elo_home_share = elo_factor / (1.0 + elo_factor)
    # A rating difference based on very few appearances is noisy. Scale its
    # influence by each club's prior same-league sample instead of treating
    # debutants and established teams as equally reliable.
    home_elo_confidence = min(1.0, len(home_history) / float(ELO_CONFIDENCE_MATCHES))
    away_elo_confidence = min(1.0, len(away_history) / float(ELO_CONFIDENCE_MATCHES))
    elo_confidence = min(home_elo_confidence, away_elo_confidence)
    elo_adjustment = (elo_home_share - 0.5) * 0.22 * elo_confidence
    lambda_home *= (1.0 + elo_adjustment)
    lambda_away *= (1.0 - elo_adjustment)

    lambda_home = max(0.20, min(3.8, lambda_home))
    lambda_away = max(0.20, min(3.5, lambda_away))

    return round(lambda_home, 3), round(lambda_away, 3), {
        "home_history_matches": len(home_history),
        "away_history_matches": len(away_history),
        "home_split_matches_used": hn,
        "away_split_matches_used": an,
        "league_matches_used": league_matches,
        "elo_matches_used": elo_matches,
        "home_elo": round(home_elo, 1),
        "away_elo": round(away_elo, 1),
        "league_scope": "same_competition",
        "method": "Forme pondérée dans le temps + moyennes de ligue + Elo + Poisson-Dixon-Coles",
        "recency_half_life_days": RECENCY_HALF_LIFE_DAYS,
        "score_grid_max_goals": MAX_GOALS,
        "elo_k": ELO_K,
        "home_elo_advantage": HOME_ELO_ADVANTAGE,
        "dixon_coles_rho": DIXON_COLES_RHO,
        "elo_confidence_matches": ELO_CONFIDENCE_MATCHES,
        "elo_confidence": round(elo_confidence, 3),
        "bayesian_prior_matches": BAYESIAN_PRIOR_MATCHES
    }


def poisson(k, lam):
    return math.exp(-lam) * (lam ** k) / math.factorial(k)


def score_distribution(lh, la):
    matrix = []
    rho = DIXON_COLES_RHO

    for h in range(MAX_GOALS + 1):
        for a in range(MAX_GOALS + 1):
            p = poisson(h, lh) * poisson(a, la)
            # Facteurs Dixon-Coles standards pour les quatre scores faibles.
            # Avec les bornes de rho (-0.15..0.05) et des taux attendus
            # (lambda_home <= 3.8, lambda_away <= 3.5), ces facteurs restent
            # strictement positifs : aucun plancher artificiel n'est requis.
            if h == 0 and a == 0:
                p *= 1 - lh * la * rho
            elif h == 0 and a == 1:
                p *= 1 + lh * rho
            elif h == 1 and a == 0:
                p *= 1 + la * rho
            elif h == 1 and a == 1:
                p *= 1 - rho

            matrix.append({
                "score": f"{h}-{a}",
                "home_goals": h,
                "away_goals": a,
                "probability": p
            })

    total = sum(x["probability"] for x in matrix) or 1.0
    for item in matrix:
        item["probability"] = round(item["probability"] / total * 100, 4)
    matrix.sort(key=lambda x: x["probability"], reverse=True)
    return matrix


def make_prediction(results, home, away, match_date, league, fixture=None):
    home_hist = team_history(results, home, match_date, league)
    away_hist = team_history(results, away, match_date, league)
    lh, la, sample = estimate_rates(
        home_hist, away_hist, results, league, match_date, home, away
    )
    dist = score_distribution(lh, la)
    markets = derive_markets(dist)
    advanced = derive_advanced_markets(results, home, away, match_date, league)
    markets["available"].update(advanced["available"])
    markets["unavailable"] = ["Buteurs"] + advanced["unavailable"]
    markets["samples"] = advanced["samples"]
    markets["data_quality"].update({
        "half_time_scores": "historical_sample" if "ht_ft" in advanced["available"] else "insufficient_data",
        "cards": "historical_sample" if "cards" in advanced["available"] else "insufficient_data",
        "corners": "historical_sample" if "corners" in advanced["available"] else "insufficient_data"
    })
    markets["method_note"] += " " + advanced["method_note"]
    context = derive_match_context(results, home, away, match_date, league)
    context["weather"] = derive_weather_context(fixture or {"date": match_date})

    # Une seule source de vérité pour les probabilités 1X2 :
    # les outcomes API reprennent exactement les valeurs arrondies exposées
    # dans le marché 1X2, lui-même agrégé depuis la distribution de scores.
    one_x_two = markets.get("available", {}).get("1x2", {})
    home_win = float(one_x_two.get("1", 0.0))
    draw = float(one_x_two.get("X", 0.0))
    away_win = float(one_x_two.get("2", 0.0))

    market_consistency = {
        "version": 1,
        "score_exact_top1": dist[0]["score"],
        "score_exact_and_core_markets_share_distribution": True,
        "core_markets": [
            "1x2", "double_chance", "btts", "over_under",
            "european_handicap"
        ],
        "independent_historical_markets": ["ht_ft", "cards", "corners"],
        "note": (
            "Le score exact est le score individuel le plus probable. "
            "Le 1X2 et les autres marchés cœur sont les sommes de plusieurs "
            "scores de la même distribution : leurs choix peuvent donc "
            "différer sans contradiction. HT/FT, cartons et corners "
            "proviennent de modèles historiques distincts."
        )
    }

    return {
        "top_scores": [
            {"score": dist[0]["score"], "probability": round(dist[0]["probability"], 2)}
        ],
        "distribution": dist,
        "expected_goals": {"home": lh, "away": la},
        "outcomes": {
            "home_win": home_win,
            "draw": draw,
            "away_win": away_win
        },
        "market_consistency": market_consistency,
        "sample": sample,
        "markets": markets,
        "context": context,
        "model": "ELVYS Poisson-Elo V4.1 — Open Matchday"
    }


def fixture_key(league, date, home, away):
    raw = "|".join([
        league, date, canonical_team_name(home), canonical_team_name(away)
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def save_prediction(fid, kickoff, league, home, away, prediction):
    # Le premier pronostic pour cette rencontre reste verrouillé, même si
    # la source renvoie ensuite une autre graphie des noms ou une autre heure.
    with _db_lock, db() as conn:
        existing = conn.execute("""
            SELECT fixture_id,home,away FROM predictions
            WHERE league=? AND substr(kickoff,1,10)=?
            ORDER BY created_at ASC
        """, (league, (kickoff or "")[:10])).fetchall()
        for item in existing:
            if teams_match(home, item["home"]) and teams_match(away, item["away"]):
                return item["fixture_id"]
        conn.execute("""
        INSERT OR IGNORE INTO predictions
        (fixture_id,kickoff,league,home,away,prediction_json,created_at,settled)
        VALUES (?,?,?,?,?,?,?,0)
        """, (
            fid, kickoff, league, home, away,
            json.dumps(prediction),
            datetime.now(timezone.utc).isoformat()
        ))
        return fid


def pending_leagues():
    with db() as conn:
        rows = conn.execute(
            "SELECT DISTINCT league FROM predictions WHERE settled=0"
        ).fetchall()
    return {row["league"] for row in rows if row["league"]}


def matching_result_for_prediction(prediction, valid_results):
    """Retourne un résultat seulement si l'identité est unique et le score cohérent."""
    matches = [
        (score, result) for score, result in valid_results
        if same_fixture_identity(
            prediction["league"], prediction["kickoff"],
            prediction["home"], prediction["away"],
            result.get("_league"), result.get("date"),
            result.get("home"), result.get("away")
        )
    ]
    if not matches:
        return None

    distinct_scores = {score for score, _ in matches}
    if len(distinct_scores) != 1:
        log.warning(
            "Règlement suspendu : résultats contradictoires pour %s — %s / %s",
            prediction["league"], prediction["home"], prediction["away"]
        )
        return None

    # Si plusieurs fournisseurs/lignes donnent le même score, garder la ligne
    # la plus complète pour préserver les statistiques des marchés secondaires.
    return max(
        matches,
        key=lambda pair: sum(
            value not in (None, "") for key, value in pair[1].items()
            if key != "_league"
        )
    )


def settle_from_results(results):
    settled = 0
    if not results:
        return settled

    with _db_lock, db() as conn:
        pending = conn.execute("""
            SELECT p.fixture_id,p.kickoff,p.league,p.home,p.away,p.settled
            FROM predictions p
            LEFT JOIN prediction_settlements s ON s.fixture_id=p.fixture_id
            WHERE p.settled=0 OR s.fixture_id IS NULL
        """).fetchall()

        valid_results = []
        for result in results:
            score = valid_score(result)
            if score is not None:
                valid_results.append((score, result))

        for item in pending:
            match = matching_result_for_prediction(item, valid_results)
            if match is None:
                continue
            score, result = match
            if not item["settled"]:
                conn.execute("""
                    UPDATE predictions
                    SET home_goals=?, away_goals=?, settled=1
                    WHERE fixture_id=? AND settled=0
                """, (score[0], score[1], item["fixture_id"]))
                settled += 1
            conn.execute("""
                INSERT OR REPLACE INTO prediction_settlements
                (fixture_id,result_json,settled_at) VALUES (?,?,?)
            """, (
                item["fixture_id"], json.dumps(result, ensure_ascii=False),
                datetime.now(timezone.utc).isoformat()
            ))
    return settled


def load_results_for_leagues(result_paths, leagues):
    selected = [path for path in result_paths if league_from_path(path) in leagues]
    csv_map, errors = fetch_many(selected)
    rows = []
    for path, data in csv_map.items():
        league = league_from_path(path)
        for row in data:
            row["_league"] = league
            rows.append(row)
    return rows, errors


@app.get("/", response_class=HTMLResponse)
def home():
    return FileResponse("static/index.html")


@app.get("/health")
def health():
    return {"ok": True, "version": APP_VERSION, "provider": "Open Matchday"}


@app.get("/api/status")
def status():
    try:
        fixture_paths, result_paths = data_tree()
        data_ok = True
        error = None
    except Exception as exc:
        fixture_paths, result_paths = [], []
        data_ok, error = False, str(exc)[:200]

    return {
        "provider_configured": data_ok,
        "provider": "Open Matchday (CSV GitHub)",
        "competitions_available": len(fixture_paths),
        "sources": {
            "Open Matchday": "connected" if data_ok else "error",
            "ESPN": "public_partial_coverage",
            "Forebet": "not_connected",
            "FootballPredictions.net": "not_connected",
            "BettingClosed": "not_connected"
        },
        "model": "Moteur Poisson-Elo V4.1 · marchés FT V5.0",
        "history_matches_per_team": HISTORY_MATCHES,
        "database": "Neon PostgreSQL" if DATABASE_URL and DB_PATH == CONFIGURED_DB_PATH else "SQLite",
        "season": SEASON_CODE,
        "download_workers": MAX_WORKERS,
        "cache_seconds": CACHE_SECONDS,
        "market_version": "5.0",
        "factor_availability": {
            "recent_form": "available_from_open_matchday_results",
            "home_away_form": "estimated_from_available_results",
            "league_strength": "estimated_from_same_competition_results",
            "elo": "estimated_from_same_competition_results",
            "competition_standings": "reconstructed_from_same_competition_results",
            "match_importance_proxy": "table_context_only_not_motivation",
            "rest_days": "same_competition_only_partial_coverage",
            "head_to_head": "historical_same_competition_only",
            "injuries": "not_available",
            "suspensions": "not_available",
            "lineups": "not_available",
            "pitch": "not_available",
            "weather": "optional_open_meteo_requires_fixture_stadium_coordinates",
            "motivation": "not_available",
            "referee": "not_available"
        },
        "note": "Interface V5.0 · moteur prédictif Poisson-Elo V4.1 · marchés FT dérivés V5.0. Open Matchday fournit calendrier et résultats ; ESPN public fournit les scores en direct avec couverture partielle. Les autres facteurs non couverts sont signalés comme indisponibles et ne sont pas inventés.",
        "error": error
    }


@app.get("/api/data-quality")
def data_quality():
    """Audit structurel et couverture réelle des statistiques disponibles par compétition."""
    try:
        fixture_paths, result_paths = data_tree()
        fixture_map, fixture_errors = fetch_many(fixture_paths)
        result_map, result_errors = fetch_many(result_paths)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Audit des sources indisponible.") from exc

    metric_fields = {
        "results_with_ht_scores": ("ht_home", "ht_away"),
        "results_with_cards": ("home_yellow", "away_yellow", "home_red", "away_red"),
        "results_with_corners": ("home_corners", "away_corners"),
        "results_with_shots": ("home_shots", "away_shots"),
        "results_with_shots_on_target": ("home_target", "away_target")
    }

    def present_nonnegative(row, field):
        try:
            return int(row.get(field, "")) >= 0
        except (TypeError, ValueError):
            return False

    def coverage(count, total):
        return round(count / total * 100.0, 1) if total else None

    competitions = {}
    all_fixture_rows = []
    def stats_for(path):
        league = league_from_path(path)
        return competitions.setdefault(league, {
            "competition": league, "fixtures": 0, "results": 0,
            "fixtures_missing_teams": 0, "fixtures_missing_dates": 0,
            "results_missing_dates": 0, "results_invalid_scores": 0,
            "duplicate_fixtures": 0, "duplicate_results": 0,
            **{key: 0 for key in metric_fields},
            "first_date": None, "last_date": None,
            "_fixture_keys": set(), "_result_keys": set()
        })

    for path, rows in fixture_map.items():
        item = stats_for(path)
        for row in rows:
            row["_league"] = league_from_path(path)
            all_fixture_rows.append(row)
            item["fixtures"] += 1
            day = (row.get("date") or "")[:10]
            home_team = (row.get("home") or "").strip()
            away_team = (row.get("away") or "").strip()
            if not home_team or not away_team:
                item["fixtures_missing_teams"] += 1
            if not parse_date(row):
                item["fixtures_missing_dates"] += 1
            else:
                item["first_date"] = min(item["first_date"], day) if item["first_date"] else day
                item["last_date"] = max(item["last_date"], day) if item["last_date"] else day
            key = (day, normalize_name(home_team), normalize_name(away_team))
            if key in item["_fixture_keys"]:
                item["duplicate_fixtures"] += 1
            item["_fixture_keys"].add(key)

    for path, rows in result_map.items():
        item = stats_for(path)
        for row in rows:
            item["results"] += 1
            day = (row.get("date") or "")[:10]
            if not parse_date(row):
                item["results_missing_dates"] += 1
            else:
                item["first_date"] = min(item["first_date"], day) if item["first_date"] else day
                item["last_date"] = max(item["last_date"], day) if item["last_date"] else day
            if valid_score(row) is None:
                item["results_invalid_scores"] += 1
            for metric, fields in metric_fields.items():
                if all(present_nonnegative(row, field) for field in fields):
                    item[metric] += 1
            key = (day, normalize_name(row.get("home")), normalize_name(row.get("away")))
            if key in item["_result_keys"]:
                item["duplicate_results"] += 1
            item["_result_keys"].add(key)

    schedule_conflicts, blocked_schedule_indexes = detect_schedule_conflicts(all_fixture_rows)
    for item in competitions.values():
        item["schedule_conflict_fixtures"] = sum(
            1 for index in blocked_schedule_indexes
            if index < len(all_fixture_rows)
            and (all_fixture_rows[index].get("_league") or "unknown") == item["competition"]
        )

    output = []
    total_keys = ["fixtures", "results", "fixtures_missing_teams",
                  "fixtures_missing_dates", "results_missing_dates",
                  "results_invalid_scores", "duplicate_fixtures", "duplicate_results",
                  "schedule_conflict_fixtures", *metric_fields.keys()]
    totals = {key: 0 for key in total_keys}
    for item in competitions.values():
        item.pop("_fixture_keys", None)
        item.pop("_result_keys", None)
        for key in total_keys:
            totals[key] += item[key]
        item["coverage"] = {
            metric: coverage(item[key], item["results"])
            for metric, key in (("half_time", "results_with_ht_scores"),
                                ("cards", "results_with_cards"),
                                ("corners", "results_with_corners"),
                                ("shots", "results_with_shots"),
                                ("shots_on_target", "results_with_shots_on_target"))
        }
        output.append(item)
    output.sort(key=lambda item: item["competition"])
    global_coverage = {
        metric: coverage(totals[key], totals["results"])
        for metric, key in (("half_time", "results_with_ht_scores"),
                            ("cards", "results_with_cards"),
                            ("corners", "results_with_corners"),
                            ("shots", "results_with_shots"),
                            ("shots_on_target", "results_with_shots_on_target"))
    }
    warnings = fixture_errors + result_errors
    return {
        "provider": "Open Matchday", "season": SEASON_CODE,
        "competitions_scanned": len(output),
        "fixture_files_scanned": len(fixture_map),
        "result_files_scanned": len(result_map),
        "files_with_errors": len(warnings),
        "totals": totals, "coverage": global_coverage, "competitions": output,
        "schedule_conflicts": schedule_conflicts[:50],
        "warnings": warnings[:8],
        "note": "La couverture indique la part des résultats avec tous les champs requis renseignés. Une valeur absente n’est jamais considérée comme zéro ; la couverture varie selon la compétition. Les conflits de calendrier signalent une équipe programmée dans plusieurs matchs à la même date et à la même heure."
    }

@app.get("/api/competitions")
def competitions():
    try:
        fixture_paths, result_paths = data_tree()
        paths = sorted(set(fixture_paths + result_paths))
        names = sorted(set(league_from_path(path) for path in paths))
        return {
            "count": len(names),
            "csv_files_available": len(paths),
            "competitions": names
        }
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Impossible de lire l'index Open Matchday: {str(exc)[:180]}"
        )


@app.get("/api/fixtures")
def fixtures(date: Optional[str] = Query(default=None)):
    date = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    try:
        datetime.strptime(date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Date invalide. Format attendu : AAAA-MM-JJ."
        )

    try:
        fixture_paths, result_paths = data_tree()
        fixture_map, fixture_errors = fetch_many(fixture_paths)

        todays = []
        for path, rows in fixture_map.items():
            league = league_from_path(path)
            for row in rows:
                if (row.get("date") or "")[:10] == date:
                    row["_league"] = league
                    todays.append(row)

        schedule_conflicts, blocked_schedule_indexes = detect_schedule_conflicts(todays)
        relevant_leagues = {row["_league"] for row in todays}
        relevant_leagues.update(pending_leagues())
        result_rows, result_errors = load_results_for_leagues(
            result_paths, relevant_leagues
        )
        settled = settle_from_results(result_rows)

        now_utc = datetime.now(timezone.utc)
        out = []

        for fixture_index, row in enumerate(todays):
            if fixture_index in blocked_schedule_indexes:
                continue
            home_team = (row.get("home") or "").strip()
            away_team = (row.get("away") or "").strip()
            if not home_team or not away_team:
                continue

            kickoff, kickoff_time_known = fixture_kickoff_info(date, row)

            # Sans heure source, ne pas inventer midi ni exclure le match
            # comme s'il avait déjà commencé.
            if kickoff_time_known:
                kickoff_dt = datetime.fromisoformat(kickoff).astimezone(timezone.utc)
                if kickoff_dt <= now_utc:
                    continue

            league = row["_league"]
            fid = fixture_key(league, date, home_team, away_team)
            prediction = make_prediction(
                result_rows, home_team, away_team, date, league, fixture=row
            )
            fid = save_prediction(fid, kickoff, league, home_team, away_team, prediction)

            with db() as conn:
                saved = conn.execute(
                    "SELECT prediction_json,created_at FROM predictions WHERE fixture_id=?",
                    (fid,)
                ).fetchone()

            locked = json.loads(saved["prediction_json"])
            out.append({
                "id": fid,
                "time": kickoff if kickoff_time_known else None,
                "kickoff_time_known": kickoff_time_known,
                "status": "NS",
                "league": league,
                "home": home_team,
                "away": away_team,
                "predictions": locked["top_scores"],
                "distribution": locked["distribution"],
                "expected_goals": locked.get("expected_goals", {}),
                "outcomes": locked.get("outcomes", {}),
                "model": locked.get("model", "Version précédente"),
                "locked_at": saved["created_at"],
                "sample": locked.get("sample", {}),
                "markets": locked.get("markets", {}),
                "context": locked.get("context", {})
            })

        out.sort(key=lambda x: x["time"] or f"{date}T12:00:00+01:00")
        return {
            "date": date,
            "fixtures": out,
            "schedule_conflicts": schedule_conflicts,
            "excluded_schedule_conflict_fixtures": len(blocked_schedule_indexes),
            "notice": (
                "Source: Open Matchday. Modèle V4 avec pondération temporelle, "
                "moyennes de compétition et Elo. Les pronostics déjà enregistrés "
                "restent verrouillés. Les sources externes ne sont pas connectées."
                + (f" Attention: {len(blocked_schedule_indexes)} rencontre(s) écartée(s) pour conflit de calendrier." if blocked_schedule_indexes else "")
            ),
            "provider": "Open Matchday",
            "competitions_scanned": len(fixture_map),
            "competitions_with_matches": len(relevant_leagues),
            "settlement": {"settled_now": settled},
            "data_warnings": (fixture_errors + result_errors)[:8]
        }

    except requests.RequestException as exc:
        log.exception("Open Matchday download failed")
        return {
            "date": date,
            "fixtures": [],
            "notice": "Impossible de télécharger les fichiers Open Matchday.",
            "error": str(exc)[:200]
        }
    except Exception as exc:
        log.exception("Fixture processing failed")
        return {
            "date": date,
            "fixtures": [],
            "notice": "Erreur pendant l'analyse des rencontres.",
            "error": str(exc)[:200]
        }

@app.get("/api/results")
def historical_results(date: Optional[str] = Query(default=None)):
    date = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    try:
        datetime.strptime(date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Date invalide. Format attendu : AAAA-MM-JJ."
        )

    try:
        _, result_paths = data_tree()
        result_map, errors = fetch_many(result_paths)

        all_results = []
        matches = []

        for path, rows in result_map.items():
            league = league_from_path(path)

            for row in rows:
                row["_league"] = league
                all_results.append(row)

                if (row.get("date") or "")[:10] != date:
                    continue

                score = valid_score(row)
                if score is None:
                    continue

                matches.append({
                    "league": league,
                    "date": date,
                    "home": row.get("home", ""),
                    "away": row.get("away", ""),
                    "home_goals": score[0],
                    "away_goals": score[1],
                    "actual_score": f"{score[0]}-{score[1]}"
                })

        settled_now = settle_from_results(all_results)

        with db() as conn:
            saved = conn.execute("""
                SELECT fixture_id, league, home, away,
                       prediction_json, created_at,
                       home_goals, away_goals, settled
                FROM predictions
                WHERE substr(kickoff, 1, 10) = ?
            """, (date,)).fetchall()

        prediction_index = {}
        for item in sorted(saved, key=lambda row: row["created_at"] or ""):
            key = (
                item["league"],
                canonical_team_name(item["home"]),
                canonical_team_name(item["away"])
            )
            prediction_index.setdefault(key, item)

        for match in matches:
            key = (
                match["league"],
                canonical_team_name(match["home"]),
                canonical_team_name(match["away"])
            )

            saved_prediction = prediction_index.get(key)

            if saved_prediction:
                prediction = json.loads(
                    saved_prediction["prediction_json"]
                )
                actual_score = match["actual_score"]
                top_scores = prediction.get("top_scores", [])

                match["prediction_saved"] = True
                match["predicted_score"] = (
                    top_scores[0]["score"] if top_scores else None
                )
                match["exact_hit"] = (
                    match["predicted_score"] == actual_score
                )
                match["prediction_locked_at"] = saved_prediction["created_at"]
            else:
                match["prediction_saved"] = False
                match["predicted_score"] = None
                match["exact_hit"] = None
                match["prediction_locked_at"] = None

        matches.sort(key=lambda x: (x["league"], x["home"]))

        return {
            "date": date,
            "count": len(matches),
            "matches": matches,
            "settled_now": settled_now,
            "data_warnings": errors[:8],
            "provider": "Open Matchday"
        }

    except Exception as exc:
        log.exception("Historical results failed")
        raise HTTPException(
            status_code=502,
            detail=f"Impossible de récupérer les résultats : {str(exc)[:180]}"
        ) 
# ESPN public site API (non officielle). Couverture variable selon les compétitions.
LIVE_LEAGUES = {
    "eng.1": "Angleterre · Premier League", "eng.2": "Angleterre · Championship",
    "eng.3": "Angleterre · League One", "eng.4": "Angleterre · League Two",
    "esp.1": "Espagne · La Liga", "esp.2": "Espagne · Segunda División",
    "ger.1": "Allemagne · Bundesliga", "ger.2": "Allemagne · 2. Bundesliga",
    "ita.1": "Italie · Serie A", "ita.2": "Italie · Serie B",
    "fra.1": "France · Ligue 1", "fra.2": "France · Ligue 2",
    "uefa.champions": "UEFA · Ligue des champions", "uefa.europa": "UEFA · Ligue Europa",
    "uefa.europa.conf": "UEFA · Ligue Conférence", "por.1": "Portugal · Primeira Liga",
    "ned.1": "Pays-Bas · Eredivisie", "bel.1": "Belgique · Pro League",
    "tur.1": "Turquie · Süper Lig", "usa.1": "États-Unis · MLS",
    "bra.1": "Brésil · Serie A", "mex.1": "Mexique · Liga MX",
    "arg.1": "Argentine · Liga Profesional", "sco.1": "Écosse · Premiership",
    "ksa.1": "Arabie saoudite · Pro League", "rsa.1": "Afrique du Sud · Premier League",
    "caf.nations": "Afrique · Coupe d'Afrique des Nations",
    "caf.nations_qual": "Afrique · Qualifications CAN",
    "caf.champions": "Afrique · Ligue des champions CAF",
    "caf.confed": "Afrique · Coupe de la Confédération CAF",
    "fifa.world": "FIFA · Coupe du monde", "fifa.friendly": "International · Matchs amicaux",
}
_live_cache = {"at": 0.0, "payload": None}
_live_lock = threading.Lock()


def _espn_event_status(event):
    competition = (event.get("competitions") or [{}])[0]
    return event.get("status") or competition.get("status") or {}


def _is_espn_event_live(event):
    status = _espn_event_status(event)
    kind = status.get("type") or {}
    state = str(kind.get("state") or "").strip().lower()
    name = str(kind.get("name") or "").strip().upper()
    return state in {"in", "live", "in_progress"} or name in {
        "STATUS_IN_PROGRESS", "STATUS_HALFTIME", "STATUS_END_PERIOD"
    }


def _is_espn_event_finished(event):
    status = _espn_event_status(event)
    kind = status.get("type") or {}
    state = str(kind.get("state") or "").strip().lower()
    name = str(kind.get("name") or "").strip().upper()
    completed = state in {"post", "final", "completed"} or name in {
        "STATUS_FINAL", "STATUS_FINAL_OT", "STATUS_FINAL_P"
    }
    if not completed:
        return False
    competition = (event.get("competitions") or [{}])[0]
    competitors = competition.get("competitors") or []
    home = next((x for x in competitors if x.get("homeAway") == "home"), {})
    away = next((x for x in competitors if x.get("homeAway") == "away"), {})
    # Un statut final sans deux scores numériques n'est pas un résultat exploitable.
    try:
        return int(home.get("score")) >= 0 and int(away.get("score")) >= 0
    except (TypeError, ValueError):
        return False


def _parse_espn_finished_events(payload, league_name, source):
    finished = []
    for event in payload.get("events") or []:
        if not _is_espn_event_finished(event):
            continue
        competition = (event.get("competitions") or [{}])[0]
        competitors = competition.get("competitors") or []
        home = next((x for x in competitors if x.get("homeAway") == "home"), {})
        away = next((x for x in competitors if x.get("homeAway") == "away"), {})
        home_team = (home.get("team") or {}).get("displayName")
        away_team = (away.get("team") or {}).get("displayName")
        if not home_team or not away_team:
            continue
        try:
            home_score, away_score = int(home.get("score")), int(away.get("score"))
        except (TypeError, ValueError):
            continue
        finished.append({
            "id": str(event.get("id") or ""), "league": league_name,
            "home": home_team, "away": away_team,
            "home_score": home_score, "away_score": away_score,
            "actual_score": f"{home_score}-{away_score}",
            "date": (event.get("date") or "")[:10],
            "status": "Terminé", "source": source,
            "detail": "Résultat final fourni par ESPN",
        })
    return finished


def _parse_espn_live_events(payload, league_name, source):
    games = []
    for event in payload.get("events") or []:
        if not _is_espn_event_live(event):
            continue
        competition = (event.get("competitions") or [{}])[0]
        competitors = competition.get("competitors") or []
        home = next((x for x in competitors if x.get("homeAway") == "home"), {})
        away = next((x for x in competitors if x.get("homeAway") == "away"), {})
        home_team = (home.get("team") or {}).get("displayName")
        away_team = (away.get("team") or {}).get("displayName")
        if not home_team or not away_team:
            continue
        status = _espn_event_status(event)
        kind = status.get("type") or {}
        games.append({
            "id": str(event.get("id") or ""), "league": league_name,
            "home": home_team, "away": away_team,
            "home_score": home.get("score", "—"), "away_score": away.get("score", "—"),
            "minute": kind.get("displayClock") or status.get("displayClock") or (
                f"Période {kind.get('period') or status.get('period')}" if (kind.get("period") or status.get("period")) else "En cours"
            ),
            "status": kind.get("detail") or kind.get("shortDetail") or kind.get("name") or "Match en cours",
            "detail": kind.get("detail") or kind.get("shortDetail") or "Score fourni par ESPN",
            "date": event.get("date"), "source": source,
        })
    return games


@app.get("/api/live")
def live_matches():
    now = time.time()
    with _live_lock:
        if _live_cache["payload"] is not None and now - _live_cache["at"] < 20:
            return _live_cache["payload"]

    games, finished_games, errors = [], [], []
    successful_scoreboards = 0
    headers = {"User-Agent": "Mozilla/5.0 (compatible; ELVYS-FOOTBALL-AI/1.0)"}

    def fetch_scoreboard(item):
        slug, league_name = item
        primary = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard"
        fallback = f"https://cdn.espn.com/core/soccer/scoreboard?xhr=1&league={slug}"
        first_error = None
        try:
            response = requests.get(primary, timeout=8, headers=headers)
            response.raise_for_status()
            payload = response.json()
            if payload.get("events"):
                return slug, league_name, payload, "ESPN Site API"
        except Exception as exc:
            first_error = str(exc)[:100]
        try:
            response = requests.get(fallback, timeout=8, headers=headers)
            response.raise_for_status()
            payload = response.json()
            if not payload.get("events") and isinstance(payload.get("content"), dict):
                payload = payload["content"]
            return slug, league_name, payload, "ESPN CDN"
        except Exception as exc:
            message = str(exc)[:100]
            if first_error:
                message = f"Site API: {first_error}; CDN: {message}"
            raise RuntimeError(message)

    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = {pool.submit(fetch_scoreboard, item): item for item in LIVE_LEAGUES.items()}
        for future in as_completed(futures):
            slug, league_name = futures[future]
            try:
                _, _, payload, source = future.result()
                successful_scoreboards += 1
                games.extend(_parse_espn_live_events(payload, league_name, source))
                finished_games.extend(_parse_espn_finished_events(payload, league_name, source))
            except Exception as exc:
                errors.append(f"{slug}: {str(exc)[:180]}")

    unique = {}
    for game in games:
        key = game["id"] or (normalize_name(game["home"]), normalize_name(game["away"]), game.get("date"))
        unique[key] = game
    games = sorted(unique.values(), key=lambda x: x.get("date") or "")
    unique_finished = {}
    for game in finished_games:
        key = game["id"] or (normalize_name(game["home"]), normalize_name(game["away"]), game.get("date"))
        unique_finished[key] = game
    finished_games = sorted(unique_finished.values(), key=lambda x: (x.get("date") or "", x["league"]))
    result = {
        "provider": "ESPN Site API + CDN (sources publiques non officielles)",
        "matches": games, "count": len(games),
        "finished_matches": finished_games, "finished_count": len(finished_games),
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "competitions_checked": len(LIVE_LEAGUES),
        "successful_scoreboards": successful_scoreboards,
        "warning": "La couverture ESPN reste partielle. Un match du calendrier peut ne pas être couvert par ESPN ou ne pas encore être marqué en direct par la source.",
        "source_errors": errors[:8],
    }
    # Une panne générale ne doit pas être mise en cache comme un tableau vide.
    if successful_scoreboards:
        with _live_lock:
            _live_cache["at"] = time.time()
            _live_cache["payload"] = result
    return result


def evaluate_saved_markets(prediction, result):
    """Évalue uniquement les marchés réellement enregistrés et vérifiables."""
    evaluated = []
    actual_score = valid_score(result)
    if actual_score is None:
        return evaluated
    hg, ag = actual_score

    def add(name, predicted, actual, available=True):
        if not available or predicted is None or actual is None:
            return
        evaluated.append({
            "market": name, "prediction": str(predicted),
            "actual": str(actual),
            "status": "VALIDÉ" if str(predicted) == str(actual) else "PERDU"
        })

    top = prediction.get("top_scores") or []
    if top and isinstance(top[0], dict):
        add("Score exact", top[0].get("score"), f"{hg}-{ag}")

    outcomes = prediction.get("outcomes") or {}
    if all(k in outcomes for k in ("home_win", "draw", "away_win")):
        predicted = max(("home_win", "draw", "away_win"), key=lambda k: float(outcomes[k]))
        actual = "home_win" if hg > ag else "draw" if hg == ag else "away_win"
        labels = {"home_win": "1", "draw": "X", "away_win": "2"}
        add("1X2", labels[predicted], labels[actual])

    markets = (prediction.get("markets") or {}).get("available") or {}
    dc = markets.get("double_chance") or {}
    if dc:
        pick = max(dc, key=lambda k: float(dc[k]))
        actual_set = {"1X": hg >= ag, "X2": hg <= ag, "12": hg != ag}
        add("Double chance", pick, pick if actual_set.get(pick) else "AUTRE")

    btts = markets.get("btts") or {}
    if btts:
        pick = "yes" if float(btts.get("yes", 0)) >= float(btts.get("no", 0)) else "no"
        actual = "yes" if hg > 0 and ag > 0 else "no"
        add("BTTS", pick.upper(), actual.upper())

    totals = markets.get("over_under") or {}
    goals = hg + ag
    for line, probs in totals.items():
        if not isinstance(probs, dict) or not {"over", "under"}.issubset(probs):
            continue
        pick = "Over" if float(probs["over"]) >= float(probs["under"]) else "Under"
        actual = "Over" if goals > float(line) else "Under"
        add("Over/Under " + str(line), pick, actual)

    handicap = markets.get("european_handicap") or {}
    for key, probs in handicap.items():
        if not isinstance(probs, dict) or not {"home", "draw", "away"}.issubset(probs):
            continue
        pick = max(("home", "draw", "away"), key=lambda k: float(probs[k]))
        try:
            adjustment = int(key.split("_", 1)[1])
        except (ValueError, IndexError):
            continue
        adjusted = hg + adjustment
        actual = "home" if adjusted > ag else "draw" if adjusted == ag else "away"
        add("Handicap européen " + key, pick, actual)

    ht = markets.get("ht_ft")
    ht_home, ht_away = valid_score({
        "ft_home": result.get("ht_home"), "ft_away": result.get("ht_away")
    }) or (None, None)
    if isinstance(ht, dict) and ht_home is not None:
        ht_result = "1" if ht_home > ht_away else "X" if ht_home == ht_away else "2"
        ft_result = "1" if hg > ag else "X" if hg == ag else "2"
        pick = max(ht, key=lambda k: float(ht[k]))
        add("HT/FT", pick, ht_result + "/" + ft_result)

    def total_stat(keys):
        values = []
        for key in keys:
            try:
                value = int(result.get(key, ""))
                if value < 0:
                    return None
                values.append(value)
            except (TypeError, ValueError):
                return None
        return sum(values)

    for market_name, key, actual_total in (
        ("Cartons", "cards", total_stat(("home_yellow", "away_yellow", "home_red", "away_red"))),
        ("Corners", "corners", total_stat(("home_corners", "away_corners")))
    ):
        data = markets.get(key) or {}
        lines = data.get("over_under") or {}
        for line, probs in lines.items():
            if actual_total is None or not isinstance(probs, dict):
                continue
            pick = "Over" if float(probs.get("over", 0)) >= float(probs.get("under", 0)) else "Under"
            actual = "Over" if actual_total > float(line) else "Under"
            add(market_name + " O/U " + str(line), pick, actual)

    return evaluated

@app.get("/api/predictions/history")
def prediction_history():
    """Historique des pronostics et règlement séparé de chaque marché."""
    try:
        _, result_paths = data_tree()
        result_map, errors = fetch_many(result_paths)
        all_results = []
        for path, rows in result_map.items():
            league = league_from_path(path)
            for row in rows:
                row["_league"] = league
                all_results.append(row)
        settled_now = settle_from_results(all_results)
        with db() as conn:
            rows = conn.execute("""
                SELECT p.fixture_id,p.kickoff,p.league,p.home,p.away,
                       p.prediction_json,p.created_at,p.home_goals,p.away_goals,
                       p.settled,s.result_json
                FROM predictions p
                LEFT JOIN prediction_settlements s ON s.fixture_id=p.fixture_id
                ORDER BY p.created_at ASC
            """).fetchall()
        history = []
        market_totals = {}
        seen_fixtures = set()
        duplicate_predictions_ignored = 0
        for row in rows:
            identity = (
                row["league"], (row["kickoff"] or "")[:10],
                canonical_team_name(row["home"]),
                canonical_team_name(row["away"])
            )
            if identity in seen_fixtures:
                duplicate_predictions_ignored += 1
                continue
            seen_fixtures.add(identity)
            try:
                prediction = json.loads(row["prediction_json"] or "{}")
            except (TypeError, ValueError):
                prediction = {}
            try:
                result = json.loads(row["result_json"] or "{}") if row["result_json"] else {}
            except (TypeError, ValueError):
                result = {}
            predicted = ((prediction.get("top_scores") or [{}])[0]).get("score")
            done = bool(row["settled"])
            actual = (str(row["home_goals"])+"-"+str(row["away_goals"])
                      if done and row["home_goals"] is not None and row["away_goals"] is not None else None)
            hit = predicted == actual if done and predicted and actual else None
            market_results = evaluate_saved_markets(prediction, result) if done and result else []
            for item in market_results:
                counter = market_totals.setdefault(item["market"], {"validated": 0, "lost": 0, "evaluated": 0})
                counter["evaluated"] += 1
                counter["validated" if item["status"] == "VALIDÉ" else "lost"] += 1
            history.append({
                "fixture_id":row["fixture_id"],"date":(row["kickoff"] or "")[:10],
                "kickoff":row["kickoff"],"league":row["league"],"home":row["home"],
                "away":row["away"],"predicted_score":predicted,"actual_score":actual,
                "status":("VALIDÉ" if hit else "PERDU") if done else "EN ATTENTE",
                "exact_hit":hit,"market_results":market_results,
                "prediction_locked_at":row["created_at"]
            })
        history.sort(key=lambda item: item["kickoff"] or "", reverse=True)
        return {
            "count":len(history),
            "duplicate_predictions_ignored": duplicate_predictions_ignored,
            "validated":sum(1 for x in history if x["status"]=="VALIDÉ"),
            "lost":sum(1 for x in history if x["status"]=="PERDU"),
            "pending":sum(1 for x in history if x["status"]=="EN ATTENTE"),
            "market_totals":market_totals,"settled_now":settled_now,
            "matches":history,"data_warnings":errors[:8]
        }
    except Exception:
        log.exception("Prediction history failed")
        raise HTTPException(status_code=502, detail="Historique des pronostics temporairement indisponible.")
@app.get("/api/performance")
def performance():
    with db() as conn:
        rows = conn.execute("""
            SELECT prediction_json,home_goals,away_goals
            FROM predictions WHERE settled=1
        """).fetchall()
        total = conn.execute(
            "SELECT COUNT(*) FROM predictions"
        ).fetchone()[0]
        pending = conn.execute(
            "SELECT COUNT(*) FROM predictions WHERE settled=0"
        ).fetchone()[0]

    exact_top1 = 0
    exact_top5 = 0
    top1_evaluated = 0
    top5_evaluated = 0
    score_log_losses = []
    score_distribution_evaluated = 0
    outcome_brier_scores = []
    outcome_evaluated = 0
    outcome_hits = 0

    for row in rows:
        try:
            pred = json.loads(row["prediction_json"] or "{}")
        except (TypeError, ValueError):
            pred = {}
        actual_h, actual_a = row["home_goals"], row["away_goals"]
        actual_score = f"{actual_h}-{actual_a}"

        top_scores = pred.get("top_scores", [])
        if (
            isinstance(top_scores, list)
            and top_scores
            and isinstance(top_scores[0], dict)
            and isinstance(top_scores[0].get("score"), str)
        ):
            top1_evaluated += 1
            if top_scores[0]["score"] == actual_score:
                exact_top1 += 1

        distribution = pred.get("distribution", [])
        valid_distribution = []
        if isinstance(distribution, list):
            for item in distribution:
                if not isinstance(item, dict) or not isinstance(item.get("score"), str):
                    continue
                try:
                    probability = float(item.get("probability"))
                except (TypeError, ValueError):
                    continue
                if math.isfinite(probability) and 0 <= probability <= 100:
                    valid_distribution.append({
                        "score": item["score"],
                        "probability": probability
                    })

        # Le score exact principal reste unique dans l'interface. Pour évaluer
        # le top 5, on classe la distribution complète sans afficher cinq picks.
        ranked_distribution = sorted(
            valid_distribution,
            key=lambda item: item["probability"],
            reverse=True
        )
        if len(ranked_distribution) >= 5:
            top5_evaluated += 1
            if any(x["score"] == actual_score for x in ranked_distribution[:5]):
                exact_top5 += 1

        actual_probability = next(
            (x["probability"] for x in valid_distribution
             if x["score"] == actual_score),
            None
        )
        if actual_probability is not None:
            score_distribution_evaluated += 1
            score_log_losses.append(
                -math.log(max(0.0001, actual_probability / 100.0))
            )

        outcomes = pred.get("outcomes", {})
        if isinstance(outcomes, dict):
            try:
                outcome_probabilities = {
                    key: float(outcomes[key])
                    for key in ("home_win", "draw", "away_win")
                }
            except (KeyError, TypeError, ValueError):
                outcome_probabilities = {}
            if (
                len(outcome_probabilities) == 3
                and all(math.isfinite(value) and 0 <= value <= 100
                        for value in outcome_probabilities.values())
            ):
                actual_outcome = (
                    "home_win" if actual_h > actual_a
                    else "away_win" if actual_h < actual_a
                    else "draw"
                )
                predicted_outcome = max(
                    ("home_win", "draw", "away_win"),
                    key=lambda key: outcome_probabilities[key]
                )
                outcome_evaluated += 1
                if predicted_outcome == actual_outcome:
                    outcome_hits += 1

                target = {
                    "home_win": 1.0 if actual_outcome == "home_win" else 0.0,
                    "draw": 1.0 if actual_outcome == "draw" else 0.0,
                    "away_win": 1.0 if actual_outcome == "away_win" else 0.0
                }
                brier = sum(
                    (outcome_probabilities[key] / 100.0 - target[key]) ** 2
                    for key in ("home_win", "draw", "away_win")
                )
                outcome_brier_scores.append(brier)

    n = len(rows)
    return {
        "predictions_saved": total,
        "predictions_pending": pending,
        "matches_settled": n,
        "top1_evaluated": top1_evaluated,
        "top1_exact_hits": exact_top1,
        "top1_exact_rate": round(100 * exact_top1 / top1_evaluated, 2) if top1_evaluated else None,
        "top5_evaluated": top5_evaluated,
        "top5_exact_hits": exact_top5,
        "top5_exact_rate": round(100 * exact_top5 / top5_evaluated, 2) if top5_evaluated else None,
        "score_distribution_evaluated": score_distribution_evaluated,
        "outcome_evaluated": outcome_evaluated,
        "outcome_accuracy": round(100 * outcome_hits / outcome_evaluated, 2) if outcome_evaluated else None,
        "mean_exact_score_log_loss": round(mean(score_log_losses, 0), 4) if score_distribution_evaluated else None,
        "outcome_brier_score": round(mean(outcome_brier_scores, 0), 4) if outcome_evaluated else None,
        "warning": (
            "Échantillon encore insuffisant : attendre davantage de matchs réglés."
            if n < 100
            else "Mesures historiques descriptives, sans garantie de performance future."
        )
    }




@app.get("/api/performance/competitions")
def performance_by_competition():
    """Performances séparées par compétition, avec dénominateurs propres."""
    with db() as conn:
        rows = conn.execute("""
            SELECT league,prediction_json,home_goals,away_goals
            FROM predictions WHERE settled=1
        """).fetchall()

    groups = {}
    for row in rows:
        league = row["league"] or "unknown"
        item = groups.setdefault(league, {
            "league": league, "matches_settled": 0,
            "top1_evaluated": 0, "top1_hits": 0,
            "top5_evaluated": 0, "top5_hits": 0,
            "outcome_evaluated": 0, "outcome_hits": 0
        })
        item["matches_settled"] += 1
        try:
            pred = json.loads(row["prediction_json"] or "{}")
        except (TypeError, ValueError):
            pred = {}
        actual_h, actual_a = row["home_goals"], row["away_goals"]
        actual_score = f"{actual_h}-{actual_a}"

        top = pred.get("top_scores", [])
        if (isinstance(top, list) and top and isinstance(top[0], dict)
                and isinstance(top[0].get("score"), str)):
            item["top1_evaluated"] += 1
            item["top1_hits"] += int(top[0]["score"] == actual_score)

        distribution = pred.get("distribution", [])
        valid = []
        if isinstance(distribution, list):
            for score in distribution:
                if not isinstance(score, dict) or not isinstance(score.get("score"), str):
                    continue
                try:
                    probability = float(score.get("probability"))
                except (TypeError, ValueError):
                    continue
                if math.isfinite(probability) and 0 <= probability <= 100:
                    valid.append((score["score"], probability))
        ranked = sorted(valid, key=lambda x: x[1], reverse=True)
        if len(ranked) >= 5:
            item["top5_evaluated"] += 1
            item["top5_hits"] += int(actual_score in {x[0] for x in ranked[:5]})

        outcomes = pred.get("outcomes", {})
        if isinstance(outcomes, dict):
            try:
                probs = [float(outcomes[k]) for k in ("home_win", "draw", "away_win")]
            except (KeyError, TypeError, ValueError):
                probs = []
            if len(probs) == 3 and all(math.isfinite(p) and 0 <= p <= 100 for p in probs):
                actual = 0 if actual_h > actual_a else 2 if actual_h < actual_a else 1
                item["outcome_evaluated"] += 1
                item["outcome_hits"] += int(max(range(3), key=lambda i: probs[i]) == actual)

    output = []
    for item in groups.values():
        for market in ("top1", "top5", "outcome"):
            count = item[f"{market}_evaluated"]
            hits = item[f"{market}_hits"]
            item[f"{market}_accuracy"] = round(100 * hits / count, 2) if count else None
        output.append(item)
    output.sort(key=lambda x: (-x["matches_settled"], x["league"]))
    return {"competitions": output, "count": len(output)}



@app.get("/api/performance/calibration")
def performance_calibration():
    """Reliability des probabilités 1X2 sur les prédictions déjà réglées."""
    with db() as conn:
        rows = conn.execute("""
            SELECT prediction_json,home_goals,away_goals
            FROM predictions WHERE settled=1
        """).fetchall()

    keys = ("home_win", "draw", "away_win")
    buckets = {key: [{"lower": lower, "upper": lower + 10, "count": 0,
                      "probability_sum": 0.0, "observed_sum": 0}
                     for lower in range(0, 100, 10)] for key in keys}
    for row in rows:
        try:
            prediction = json.loads(row["prediction_json"] or "{}")
        except (TypeError, ValueError):
            continue
        outcomes = prediction.get("outcomes", {})
        if not isinstance(outcomes, dict):
            continue
        try:
            raw = [float(outcomes[key]) for key in keys]
        except (KeyError, TypeError, ValueError):
            continue
        if not all(math.isfinite(value) and 0 <= value <= 100 for value in raw):
            continue
        total = sum(raw)
        if total <= 0:
            continue
        probabilities = [value / total * 100 for value in raw]
        actual = 0 if row["home_goals"] > row["away_goals"] else 2 if row["home_goals"] < row["away_goals"] else 1
        for index, key in enumerate(keys):
            probability = probabilities[index]
            bucket = buckets[key][min(9, int(probability // 10))]
            bucket["count"] += 1
            bucket["probability_sum"] += probability
            bucket["observed_sum"] += int(actual == index)

    valid_predictions = max(
        (sum(bucket["count"] for bucket in values)
         for values in buckets.values()),
        default=0
    )

    output = {}
    for key, values in buckets.items():
        output[key] = []
        for bucket in values:
            count = bucket["count"]
            output[key].append({
                "range": str(bucket["lower"]) + "-" + str(bucket["upper"]) + "%",
                "count": count,
                "mean_predicted": round(bucket["probability_sum"] / count, 2) if count else None,
                "observed_rate": round(100 * bucket["observed_sum"] / count, 2) if count else None
            })
    return {
        "outcomes": output,
        "matches_settled": len(rows),
        "predictions_with_valid_1x2": valid_predictions,
        "note": (
            "Les tableaux montrent uniquement les tranches de probabilité "
            "ayant au moins un pronostic valide. Chaque classe 1X2 est "
            "évaluée séparément ; les petits effectifs restent incertains."
        )
    }


@app.get("/api/performance/monthly")
def performance_monthly():
    """Tendance mensuelle des performances, avec couverture indépendante."""
    with db() as conn:
        rows = conn.execute("""
            SELECT kickoff,prediction_json,home_goals,away_goals
            FROM predictions WHERE settled=1
        """).fetchall()
    groups = {}
    for row in rows:
        try:
            month = datetime.strptime((row["kickoff"] or "")[:7], "%Y-%m").strftime("%Y-%m")
        except (TypeError, ValueError):
            continue
        item = groups.setdefault(month, {
            "month": month, "matches_settled": 0,
            "top1_evaluated": 0, "top1_hits": 0,
            "top5_evaluated": 0, "top5_hits": 0,
            "outcome_evaluated": 0, "outcome_hits": 0
        })
        item["matches_settled"] += 1
        try:
            pred = json.loads(row["prediction_json"] or "{}")
        except (TypeError, ValueError):
            pred = {}
        actual_h, actual_a = row["home_goals"], row["away_goals"]
        actual_score = str(actual_h) + "-" + str(actual_a)
        top = pred.get("top_scores", [])
        if isinstance(top, list) and top and isinstance(top[0], dict) and isinstance(top[0].get("score"), str):
            item["top1_evaluated"] += 1
            item["top1_hits"] += int(top[0]["score"] == actual_score)
        distribution = pred.get("distribution", [])
        valid = []
        if isinstance(distribution, list):
            for score in distribution:
                if not isinstance(score, dict) or not isinstance(score.get("score"), str):
                    continue
                try:
                    probability = float(score.get("probability"))
                except (TypeError, ValueError):
                    continue
                if math.isfinite(probability) and 0 <= probability <= 100:
                    valid.append((score["score"], probability))
        ranked = sorted(valid, key=lambda pair: pair[1], reverse=True)
        if len(ranked) >= 5:
            item["top5_evaluated"] += 1
            item["top5_hits"] += int(actual_score in {pair[0] for pair in ranked[:5]})
        outcomes = pred.get("outcomes", {})
        if isinstance(outcomes, dict):
            try:
                probs = [float(outcomes[key]) for key in ("home_win", "draw", "away_win")]
            except (KeyError, TypeError, ValueError):
                probs = []
            if len(probs) == 3 and all(math.isfinite(value) and 0 <= value <= 100 for value in probs):
                actual = 0 if actual_h > actual_a else 2 if actual_h < actual_a else 1
                item["outcome_evaluated"] += 1
                item["outcome_hits"] += int(max(range(3), key=lambda index: probs[index]) == actual)
    output = []
    for item in groups.values():
        for market in ("top1", "top5", "outcome"):
            count = item[market + "_evaluated"]
            hits = item[market + "_hits"]
            item[market + "_accuracy"] = round(100 * hits / count, 2) if count else None
        output.append(item)
    output.sort(key=lambda item: item["month"])
    return {"months": output, "count": len(output)}

@app.post("/api/settle")
def settle():
    try:
        _, result_paths = data_tree()
        leagues = pending_leagues()
        results, errors = load_results_for_leagues(result_paths, leagues)
        return {
            "settled_now": settle_from_results(results),
            "pending_leagues_checked": len(leagues),
            "data_warnings": errors[:8]
        }
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)[:200])

# Historical walk-forward simulation; kept separate from locked live predictions.
from backtesting import router as backtesting_router
app.include_router(backtesting_router)
