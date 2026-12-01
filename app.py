import os
import math
import json
import time
import sqlite3
import logging
from datetime import datetime, timezone
from typing import Optional

import requests
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles

APP_TITLE = "ELVYS FOOTBALL AI"
API_KEY = os.getenv("API_FOOTBALL_KEY", "").strip()
API_HOST = "https://v3.football.api-sports.io"
DB_PATH = os.getenv("DATABASE_PATH", "elvys_football_ai.db")
HISTORY_MATCHES = int(os.getenv("HISTORY_MATCHES", "10"))
MAX_GOALS = 7
CACHE_SECONDS = int(os.getenv("CACHE_SECONDS", "21600"))
logging.basicConfig(level=logging.INFO)
log = logging.getLogger("elvys")

app = FastAPI(title=APP_TITLE, version="2.0.0")
app.mount("/static", StaticFiles(directory="static"), name="static")

_memory_cache = {}

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS predictions (
            fixture_id INTEGER PRIMARY KEY,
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
        conn.execute("CREATE INDEX IF NOT EXISTS idx_predictions_kickoff ON predictions(kickoff)")

init_db()

def api_get(endpoint: str, params: dict):
    if not API_KEY:
        raise RuntimeError("API_FOOTBALL_KEY n'est pas configurée.")
    key = (endpoint, tuple(sorted((str(k), str(v)) for k, v in params.items())))
    now = time.time()
    cached = _memory_cache.get(key)
    if cached and now - cached[0] < CACHE_SECONDS:
        return cached[1]
    response = requests.get(
        API_HOST + endpoint,
        headers={"x-apisports-key": API_KEY},
        params=params,
        timeout=25,
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("errors"):
        raise RuntimeError(str(payload["errors"])[:250])
    data = payload.get("response", [])
    _memory_cache[key] = (now, data)
    return data

def poisson(k: int, lam: float) -> float:
    return math.exp(-lam) * (lam ** k) / math.factorial(k)

def safe_mean(values, default):
    return sum(values) / len(values) if values else default

def team_history(team_id: int):
    rows = api_get("/fixtures", {"team": team_id, "last": HISTORY_MATCHES, "status": "FT"})
    history = []
    for row in rows:
        goals = row.get("goals") or {}
        teams = row.get("teams") or {}
        home_id = (teams.get("home") or {}).get("id")
        away_id = (teams.get("away") or {}).get("id")
        hg, ag = goals.get("home"), goals.get("away")
        if hg is None or ag is None:
            continue
        is_home = home_id == team_id
        history.append({
            "is_home": is_home,
            "scored": hg if is_home else ag,
            "conceded": ag if is_home else hg,
        })
    return history

def estimate_rates(home_id: int, away_id: int, league_id: int, season: int):
    home_hist = team_history(home_id)
    away_hist = team_history(away_id)

    # Split home/away rates where samples permit; otherwise use all recent matches.
    home_home = [x for x in home_hist if x["is_home"]]
    home_all = home_hist
    away_away = [x for x in away_hist if not x["is_home"]]
    away_all = away_hist

    h_attack = safe_mean([x["scored"] for x in home_home], safe_mean([x["scored"] for x in home_all], 1.35))
    h_defence = safe_mean([x["conceded"] for x in home_home], safe_mean([x["conceded"] for x in home_all], 1.20))
    a_attack = safe_mean([x["scored"] for x in away_away], safe_mean([x["scored"] for x in away_all], 1.10))
    a_defence = safe_mean([x["conceded"] for x in away_away], safe_mean([x["conceded"] for x in away_all], 1.35))

    # Shrink small samples toward conservative league-neutral priors.
    h_n = len(home_home) if home_home else len(home_all)
    a_n = len(away_away) if away_away else len(away_all)
    h_weight = min(0.75, h_n / 10)
    a_weight = min(0.75, a_n / 10)
    h_attack = h_weight * h_attack + (1-h_weight) * 1.45
    h_defence = h_weight * h_defence + (1-h_weight) * 1.20
    a_attack = a_weight * a_attack + (1-a_weight) * 1.10
    a_defence = a_weight * a_defence + (1-a_weight) * 1.45

    # Opponent-adjusted rates; bounded to avoid unstable extremes.
    lambda_home = max(0.20, min(3.80, (h_attack * a_defence) / 1.35))
    lambda_away = max(0.20, min(3.50, (a_attack * h_defence) / 1.35))
    return round(lambda_home, 3), round(lambda_away, 3), {
        "home_history_matches": len(home_hist),
        "away_history_matches": len(away_hist),
        "home_split_matches": len(home_home),
        "away_split_matches": len(away_away),
        "method": "Poisson ajusté aux buts récents et aux splits domicile/extérieur",
    }

def score_distribution(lambda_home: float, lambda_away: float):
    matrix = []
    for h in range(MAX_GOALS + 1):
        for a in range(MAX_GOALS + 1):
            p = poisson(h, lambda_home) * poisson(a, lambda_away)
            # Dixon-Coles-style low-score adjustment, modest and bounded.
            rho = -0.06
            if h == 0 and a == 0:
                p *= max(0.80, 1 - lambda_home * lambda_away * rho)
            elif h == 0 and a == 1:
                p *= max(0.80, 1 + lambda_home * rho)
            elif h == 1 and a == 0:
                p *= max(0.80, 1 + lambda_away * rho)
            elif h == 1 and a == 1:
                p *= max(0.80, 1 - rho)
            matrix.append({"score": f"{h}-{a}", "home_goals": h, "away_goals": a, "probability": p})
    total = sum(x["probability"] for x in matrix)
    for item in matrix:
        item["probability"] = round(item["probability"] / total * 100, 3)
    matrix.sort(key=lambda x: x["probability"], reverse=True)
    return matrix

def make_prediction(home_id, away_id, league_id, season):
    lh, la, sample = estimate_rates(home_id, away_id, league_id, season)
    dist = score_distribution(lh, la)
    home_win = sum(x["probability"] for x in dist if x["home_goals"] > x["away_goals"])
    draw = sum(x["probability"] for x in dist if x["home_goals"] == x["away_goals"])
    away_win = sum(x["probability"] for x in dist if x["home_goals"] < x["away_goals"])
    return {
        "top_scores": [{"score": x["score"], "probability": round(x["probability"], 2)} for x in dist[:5]],
        "distribution": dist,
        "expected_goals": {"home": lh, "away": la},
        "outcomes": {"home_win": round(home_win, 2), "draw": round(draw, 2), "away_win": round(away_win, 2)},
        "sample": sample,
        "model": "ELVYS Poisson dynamique v2",
    }

def save_prediction(fixture_id, kickoff, league, home, away, prediction):
    with db() as conn:
        conn.execute("""
        INSERT OR IGNORE INTO predictions
        (fixture_id,kickoff,league,home,away,prediction_json,created_at,settled)
        VALUES (?,?,?,?,?,?,?,0)
        """, (fixture_id, kickoff, league, home, away, json.dumps(prediction), datetime.now(timezone.utc).isoformat()))

def settle_finished():
    if not API_KEY:
        return {"settled_now": 0, "message": "Clé API non configurée"}
    with db() as conn:
        pending = conn.execute("SELECT fixture_id FROM predictions WHERE settled=0").fetchall()
    settled = 0
    for item in pending:
        try:
            rows = api_get("/fixtures", {"id": item["fixture_id"]})
            if not rows:
                continue
            row = rows[0]
            status = (row.get("fixture", {}).get("status", {}) or {}).get("short")
            goals = row.get("goals") or {}
            if status == "FT" and goals.get("home") is not None and goals.get("away") is not None:
                with db() as conn:
                    conn.execute(
                        "UPDATE predictions SET home_goals=?,away_goals=?,settled=1 WHERE fixture_id=?",
                        (goals["home"], goals["away"], item["fixture_id"])
                    )
                settled += 1
        except Exception as exc:
            log.warning("Settlement fixture %s failed: %s", item["fixture_id"], exc)
    return {"settled_now": settled}

@app.get("/", response_class=HTMLResponse)
def home():
    return FileResponse("static/index.html")

@app.get("/health")
def health():
    return {"ok": True, "version": "2.0.0"}

@app.get("/api/status")
def status():
    return {
        "provider_configured": bool(API_KEY),
        "provider": "API-Football",
        "sources": {
            "Forebet": "not_connected",
            "FootballPredictions.net": "not_connected",
            "BettingClosed": "not_connected"
        },
        "model": "ELVYS Poisson dynamique v2",
        "history_matches_per_team": HISTORY_MATCHES,
        "database": "SQLite",
        "note": "Les trois sites de pronostics ne sont pas connectés dans cette version."
    }

@app.get("/api/fixtures")
def fixtures(date: Optional[str] = Query(default=None)):
    date = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    try:
        datetime.strptime(date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="Date invalide. Format attendu : AAAA-MM-JJ.")
    if not API_KEY:
        return {"date": date, "fixtures": [], "notice": "Configurez API_FOOTBALL_KEY dans Render pour charger les rencontres."}
    try:
        settle_info = settle_finished()
        rows = api_get("/fixtures", {"date": date})
        out = []
        for row in rows:
            f = row.get("fixture") or {}
            status_short = ((f.get("status") or {}).get("short") or "")
            # Only not-started fixtures appear in the pre-match prediction list.
            if status_short != "NS":
                continue
            teams = row.get("teams") or {}
            home = teams.get("home") or {}
            away = teams.get("away") or {}
            league = row.get("league") or {}
            try:
                prediction = make_prediction(home["id"], away["id"], league.get("id", 0), league.get("season", datetime.now().year))
            except Exception as exc:
                log.warning("Prediction failed for fixture %s: %s", f.get("id"), exc)
                prediction = None
            if prediction is None:
                continue
            kickoff = f.get("date") or ""
            save_prediction(f["id"], kickoff, league.get("name", ""), home.get("name", ""), away.get("name", ""), prediction)
            # Return the original locked prediction if one already exists.
            with db() as conn:
                saved = conn.execute("SELECT prediction_json,created_at FROM predictions WHERE fixture_id=?", (f["id"],)).fetchone()
            locked = json.loads(saved["prediction_json"])
            out.append({
                "id": f["id"], "time": kickoff, "status": status_short,
                "league": league.get("name", "Compétition inconnue"),
                "home": home.get("name", "Domicile"), "away": away.get("name", "Extérieur"),
                "predictions": locked["top_scores"],
                "distribution": locked["distribution"],
                "expected_goals": locked["expected_goals"],
                "outcomes": locked["outcomes"],
                "model": locked["model"],
                "locked_at": saved["created_at"],
                "sample": locked["sample"],
            })
        return {
            "date": date, "fixtures": out,
            "notice": "Pronostics calculés à partir des derniers matchs disponibles et enregistrés avant le coup d'envoi. Les prédictions déjà enregistrées ne sont pas écrasées. Les sources externes ne sont pas encore connectées.",
            "settlement": settle_info
        }
    except requests.RequestException as exc:
        log.exception("API-Football request failed")
        return {"date": date, "fixtures": [], "notice": "Échec de récupération API. Vérifiez la clé, le quota et la connexion.", "error": str(exc)[:180]}
    except Exception as exc:
        log.exception("Fixture processing failed")
        return {"date": date, "fixtures": [], "notice": "Erreur pendant l'analyse des rencontres.", "error": str(exc)[:180]}

@app.get("/api/performance")
def performance():
    with db() as conn:
        rows = conn.execute("SELECT prediction_json,home_goals,away_goals,settled FROM predictions WHERE settled=1").fetchall()
        total = conn.execute("SELECT COUNT(*) FROM predictions").fetchone()[0]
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
        "warning": "Échantillon encore insuffisant" if n < 100 else "Résultat historique descriptif, sans garantie future."
    }

@app.post("/api/settle")
def settle():
    return settle_finished()


    
     
    
