import os
import csv
import io
import json
import math
import time
import hashlib
import sqlite3
import logging
import unicodedata
import threading
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional

import requests
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles

APP_TITLE = "ELVYS FOOTBALL AI"
DATA_REPO = "oladeeayo/open-matchday"
DATA_BRANCH = "master"
SEASON_CODE = os.getenv("OPEN_MATCHDAY_SEASON", "2627")
DB_PATH = os.getenv("DATABASE_PATH", "elvys_football_ai.db")
HISTORY_MATCHES = max(3, min(20, int(os.getenv("HISTORY_MATCHES", "10"))))
MAX_GOALS = 7
CACHE_SECONDS = max(300, int(os.getenv("CACHE_SECONDS", "21600")))
REQUEST_TIMEOUT = 25
MAX_WORKERS = max(4, min(16, int(os.getenv("DOWNLOAD_WORKERS", "12"))))

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("elvys")

app = FastAPI(title=APP_TITLE, version="3.1.0")
app.mount("/static", StaticFiles(directory="static"), name="static")

_cache = {}
_cache_lock = threading.Lock()
_db_lock = threading.Lock()


def cached_get(url: str) -> bytes:
    """Téléchargement HTTP avec cache mémoire protégé contre les accès concurrents."""
    now = time.time()
    with _cache_lock:
        item = _cache.get(url)
        if item and now - item[0] < CACHE_SECONDS:
            return item[1]

    response = requests.get(
        url,
        timeout=REQUEST_TIMEOUT,
        headers={"User-Agent": "ELVYS-FOOTBALL-AI/3.1 (personal non-commercial project)"}
    )
    response.raise_for_status()
    content = response.content

    with _cache_lock:
        _cache[url] = (time.time(), content)
    return content


def db():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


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


init_db()


def normalize_name(value):
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(c for c in value if not unicodedata.combining(c))
    return " ".join(value.casefold().replace("&", "and").split())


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
    """Télécharge plusieurs CSV en parallèle et retourne lignes + erreurs."""
    output = {}
    errors = []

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


def team_history(results, team, before_date, league):
    """Historique limité à la même compétition pour éviter les mélanges."""
    key = normalize_name(team)
    history = []

    for row in results:
        if row.get("_league") != league:
            continue

        date = (row.get("date") or "")[:10]
        if not date or date >= before_date:
            continue

        home_key = normalize_name(row.get("home"))
        away_key = normalize_name(row.get("away"))
        if key not in (home_key, away_key):
            continue

        score = valid_score(row)
        if score is None:
            continue

        hg, ag = score
        is_home = home_key == key
        history.append({
            "date": date,
            "is_home": is_home,
            "scored": hg if is_home else ag,
            "conceded": ag if is_home else hg,
        })

    history.sort(key=lambda x: x["date"], reverse=True)
    return history[:HISTORY_MATCHES]


def mean(values, default):
    return sum(values) / len(values) if values else default


def estimate_rates(home_history, away_history):
    home_split = [x for x in home_history if x["is_home"]]
    away_split = [x for x in away_history if not x["is_home"]]

    h_attack = mean(
        [x["scored"] for x in home_split],
        mean([x["scored"] for x in home_history], 1.35)
    )
    h_defence = mean(
        [x["conceded"] for x in home_split],
        mean([x["conceded"] for x in home_history], 1.20)
    )
    a_attack = mean(
        [x["scored"] for x in away_split],
        mean([x["scored"] for x in away_history], 1.10)
    )
    a_defence = mean(
        [x["conceded"] for x in away_split],
        mean([x["conceded"] for x in away_history], 1.35)
    )

    hn = len(home_split) if home_split else len(home_history)
    an = len(away_split) if away_split else len(away_history)
    hw, aw = min(0.75, hn / 10), min(0.75, an / 10)

    h_attack = hw * h_attack + (1 - hw) * 1.45
    h_defence = hw * h_defence + (1 - hw) * 1.20
    a_attack = aw * a_attack + (1 - aw) * 1.10
    a_defence = aw * a_defence + (1 - aw) * 1.45

    lh = max(0.20, min(3.8, h_attack * a_defence / 1.35))
    la = max(0.20, min(3.5, a_attack * h_defence / 1.35))

    return round(lh, 3), round(la, 3), {
        "home_history_matches": len(home_history),
        "away_history_matches": len(away_history),
        "home_split_matches": len(home_split),
        "away_split_matches": len(away_split),
        "league_scope": "same_competition",
        "method": "Poisson indépendant ajusté aux derniers résultats de la même compétition"
    }


def poisson(k, lam):
    return math.exp(-lam) * (lam ** k) / math.factorial(k)


def score_distribution(lh, la):
    matrix = []
    rho = -0.06

    for h in range(MAX_GOALS + 1):
        for a in range(MAX_GOALS + 1):
            p = poisson(h, lh) * poisson(a, la)
            if h == 0 and a == 0:
                p *= max(0.80, 1 - lh * la * rho)
            elif h == 0 and a == 1:
                p *= max(0.80, 1 + lh * rho)
            elif h == 1 and a == 0:
                p *= max(0.80, 1 + la * rho)
            elif h == 1 and a == 1:
                p *= max(0.80, 1 - rho)

            matrix.append({
                "score": f"{h}-{a}",
                "home_goals": h,
                "away_goals": a,
                "probability": p
            })

    total = sum(x["probability"] for x in matrix) or 1
    for item in matrix:
        item["probability"] = round(item["probability"] / total * 100, 3)

    matrix.sort(key=lambda x: x["probability"], reverse=True)
    return matrix


def make_prediction(results, home, away, match_date, league):
    home_hist = team_history(results, home, match_date, league)
    away_hist = team_history(results, away, match_date, league)
    lh, la, sample = estimate_rates(home_hist, away_hist)
    dist = score_distribution(lh, la)

    home_win = sum(x["probability"] for x in dist if x["home_goals"] > x["away_goals"])
    draw = sum(x["probability"] for x in dist if x["home_goals"] == x["away_goals"])
    away_win = sum(x["probability"] for x in dist if x["home_goals"] < x["away_goals"])

    return {
        "top_scores": [
            {"score": x["score"], "probability": round(x["probability"], 2)}
            for x in dist[:5]
        ],
        "distribution": dist,
        "expected_goals": {"home": lh, "away": la},
        "outcomes": {
            "home_win": round(home_win, 2),
            "draw": round(draw, 2),
            "away_win": round(away_win, 2)
        },
        "sample": sample,
        "model": "ELVYS Poisson dynamique v3.1 — Open Matchday"
    }


def fixture_key(league, date, home, away):
    raw = "|".join([league, date, normalize_name(home), normalize_name(away)])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def save_prediction(fid, kickoff, league, home, away, prediction):
    with _db_lock, db() as conn:
        conn.execute("""
        INSERT OR IGNORE INTO predictions
        (fixture_id,kickoff,league,home,away,prediction_json,created_at,settled)
        VALUES (?,?,?,?,?,?,?,0)
        """, (
            fid, kickoff, league, home, away,
            json.dumps(prediction),
            datetime.now(timezone.utc).isoformat()
        ))


def pending_leagues():
    with db() as conn:
        rows = conn.execute(
            "SELECT DISTINCT league FROM predictions WHERE settled=0"
        ).fetchall()
    return {row["league"] for row in rows if row["league"]}


def settle_from_results(results):
    settled = 0
    if not results:
        return settled

    with _db_lock, db() as conn:
        pending = conn.execute("""
            SELECT fixture_id,kickoff,league,home,away
            FROM predictions WHERE settled=0
        """).fetchall()

        # Index des résultats pour éviter une double boucle coûteuse.
        result_index = {}
        for row in results:
            score = valid_score(row)
            if score is None:
                continue
            key = (
                row.get("_league"),
                (row.get("date") or "")[:10],
                normalize_name(row.get("home")),
                normalize_name(row.get("away"))
            )
            result_index[key] = score

        for item in pending:
            key = (
                item["league"],
                (item["kickoff"] or "")[:10],
                normalize_name(item["home"]),
                normalize_name(item["away"])
            )
            score = result_index.get(key)
            if score is None:
                continue
            conn.execute("""
                UPDATE predictions
                SET home_goals=?, away_goals=?, settled=1
                WHERE fixture_id=? AND settled=0
            """, (score[0], score[1], item["fixture_id"]))
            settled += 1

    return settled


def load_results_for_leagues(result_paths, leagues):
    selected = [
        path for path in result_paths
        if league_from_path(path) in leagues
    ]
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
    return {"ok": True, "version": "3.1.0", "provider": "Open Matchday"}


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
            "Forebet": "not_connected",
            "FootballPredictions.net": "not_connected",
            "BettingClosed": "not_connected"
        },
        "model": "ELVYS Poisson dynamique v3.1",
        "history_matches_per_team": HISTORY_MATCHES,
        "database": "SQLite",
        "season": SEASON_CODE,
        "download_workers": MAX_WORKERS,
        "cache_seconds": CACHE_SECONDS,
        "note": "Les CSV sont téléchargés en parallèle et mis en cache en mémoire. Les historiques sont limités aux compétitions des matchs analysés.",
        "error": error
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

        # Étape 1 : récupérer les fichiers de calendrier en parallèle.
        fixture_map, fixture_errors = fetch_many(fixture_paths)

        todays = []
        for path, rows in fixture_map.items():
            league = league_from_path(path)
            for row in rows:
                if (row.get("date") or "")[:10] == date:
                    row["_league"] = league
                    todays.append(row)

        # Étape 2 : ne télécharger les résultats que des ligues utiles :
        # ligues ayant des matchs aujourd'hui + ligues avec pronostics à régler.
        relevant_leagues = {row["_league"] for row in todays}
        relevant_leagues.update(pending_leagues())

        result_rows, result_errors = load_results_for_leagues(
            result_paths, relevant_leagues
        )
        settled = settle_from_results(result_rows)

        now_utc = datetime.now(timezone.utc)
        out = []

        for row in todays:
            home_team = (row.get("home") or "").strip()
            away_team = (row.get("away") or "").strip()
            if not home_team or not away_team:
                continue

            time_value = (row.get("time") or "").strip()
            if len(time_value) == 5:
                kickoff = f"{date}T{time_value}:00+01:00"
            else:
                kickoff = f"{date}T12:00:00+01:00"

            try:
                kickoff_dt = datetime.fromisoformat(kickoff).astimezone(timezone.utc)
                if kickoff_dt <= now_utc:
                    continue
            except ValueError:
                pass

            league = row["_league"]
            fid = fixture_key(league, date, home_team, away_team)
            prediction = make_prediction(
                result_rows, home_team, away_team, date, league
            )
            save_prediction(
                fid, kickoff, league, home_team, away_team, prediction
            )

            with db() as conn:
                saved = conn.execute(
                    "SELECT prediction_json,created_at FROM predictions WHERE fixture_id=?",
                    (fid,)
                ).fetchone()

            locked = json.loads(saved["prediction_json"])
            out.append({
                "id": fid,
                "time": kickoff,
                "status": "NS",
                "league": league,
                "home": home_team,
                "away": away_team,
                "predictions": locked["top_scores"],
                "distribution": locked["distribution"],
                "expected_goals": locked["expected_goals"],
                "outcomes": locked["outcomes"],
                "model": locked["model"],
                "locked_at": saved["created_at"],
                "sample": locked["sample"]
            })

        out.sort(key=lambda x: x["time"])

        return {
            "date": date,
            "fixtures": out,
            "notice": (
                "Source: Open Matchday. Calendriers téléchargés en parallèle; "
                "historiques limités aux compétitions concernées. Les pronostics "
                "sont enregistrés avant le coup d'envoi et ne sont pas écrasés. "
                "Les sites externes ne sont pas encore connectés."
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

    exact = 0
    for row in rows:
        pred = json.loads(row["prediction_json"])
        actual = f'{row["home_goals"]}-{row["away_goals"]}'
        if pred.get("top_scores") and pred["top_scores"][0]["score"] == actual:
            exact += 1

    n = len(rows)
    return {
        "predictions_saved": total,
        "matches_settled": n,
        "top1_exact_hits": exact,
        "top1_exact_rate": round(100 * exact / n, 2) if n else None,
        "warning": (
            "Échantillon encore insuffisant"
            if n < 100
            else "Mesure historique descriptive, sans garantie future."
        )
    }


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
