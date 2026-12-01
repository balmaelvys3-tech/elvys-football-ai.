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
from datetime import datetime, timezone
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
REQUEST_TIMEOUT = 30

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("elvys")
app = FastAPI(title=APP_TITLE, version="3.0.0")
app.mount("/static", StaticFiles(directory="static"), name="static")

_http = requests.Session()
_http.headers.update({"User-Agent": "ELVYS-FOOTBALL-AI/3.0 (personal non-commercial project)"})
_cache = {}

def cached_get(url: str):
    now = time.time()
    item = _cache.get(url)
    if item and now - item[0] < CACHE_SECONDS:
        return item[1]
    response = _http.get(url, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    _cache[url] = (now, response.content)
    return response.content

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db() as conn:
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
        conn.execute("CREATE INDEX IF NOT EXISTS idx_predictions_kickoff ON predictions(kickoff)")

init_db()

def normalize_name(value):
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(c for c in value if not unicodedata.combining(c))
    return " ".join(value.casefold().replace("&", "and").split())

def data_tree():
    url = f"https://api.github.com/repos/{DATA_REPO}/git/trees/{DATA_BRANCH}?recursive=1"
    raw = cached_get(url)
    payload = json.loads(raw.decode("utf-8"))
    if payload.get("truncated"):
        raise RuntimeError("L'index GitHub est tronqué; impossible de charger toutes les compétitions.")
    paths = [x["path"] for x in payload.get("tree", []) if x.get("type") == "blob"]
    fixtures, results = [], []
    suffix_f = f"fixtures_{SEASON_CODE}.csv"
    suffix_r = f"results_{SEASON_CODE}.csv"
    for path in paths:
        if path.startswith("data/") and path.endswith("/" + suffix_f):
            fixtures.append(path)
        elif path.startswith("data/") and path.endswith("/" + suffix_r):
            results.append(path)
    if not fixtures and not results:
        raise RuntimeError(f"Aucun fichier de saison {SEASON_CODE} trouvé dans Open Matchday.")
    return sorted(fixtures), sorted(results)

def csv_rows(path):
    url = f"https://raw.githubusercontent.com/{DATA_REPO}/{DATA_BRANCH}/{path}"
    raw = cached_get(url)
    text = raw.decode("utf-8-sig", errors="replace")
    return list(csv.DictReader(io.StringIO(text)))

def all_data():
    fixture_paths, result_paths = data_tree()
    fixtures, results, errors = [], [], []
    for path in fixture_paths:
        try:
            league = path.split("/")[1]
            for row in csv_rows(path):
                row["_league"] = league
                fixtures.append(row)
        except Exception as exc:
            errors.append(f"{path}: {str(exc)[:100]}")
    for path in result_paths:
        try:
            league = path.split("/")[1]
            for row in csv_rows(path):
                row["_league"] = league
                results.append(row)
        except Exception as exc:
            errors.append(f"{path}: {str(exc)[:100]}")
    return fixtures, results, len(fixture_paths), len(result_paths), errors

def valid_score(row):
    try:
        return int(row.get("ft_home", "")), int(row.get("ft_away", ""))
    except (TypeError, ValueError):
        return None

def team_history(results, team, before_date):
    key = normalize_name(team)
    history = []
    for row in results:
        date = (row.get("date") or "")[:10]
        if not date or date >= before_date:
            continue
        home_key, away_key = normalize_name(row.get("home")), normalize_name(row.get("away"))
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
    h_attack = mean([x["scored"] for x in home_split], mean([x["scored"] for x in home_history], 1.35))
    h_defence = mean([x["conceded"] for x in home_split], mean([x["conceded"] for x in home_history], 1.20))
    a_attack = mean([x["scored"] for x in away_split], mean([x["scored"] for x in away_history], 1.10))
    a_defence = mean([x["conceded"] for x in away_split], mean([x["conceded"] for x in away_history], 1.35))
    hn = len(home_split) if home_split else len(home_history)
    an = len(away_split) if away_split else len(away_history)
    hw, aw = min(.75, hn / 10), min(.75, an / 10)
    h_attack = hw * h_attack + (1 - hw) * 1.45
    h_defence = hw * h_defence + (1 - hw) * 1.20
    a_attack = aw * a_attack + (1 - aw) * 1.10
    a_defence = aw * a_defence + (1 - aw) * 1.45
    lh = max(.20, min(3.8, h_attack * a_defence / 1.35))
    la = max(.20, min(3.5, a_attack * h_defence / 1.35))
    return round(lh, 3), round(la, 3), {
        "home_history_matches": len(home_history),
        "away_history_matches": len(away_history),
        "home_split_matches": len(home_split),
        "away_split_matches": len(away_split),
        "method": "Poisson indépendant ajusté aux derniers résultats Open Matchday"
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
                p *= max(.80, 1 - lh * la * rho)
            elif h == 0 and a == 1:
                p *= max(.80, 1 + lh * rho)
            elif h == 1 and a == 0:
                p *= max(.80, 1 + la * rho)
            elif h == 1 and a == 1:
                p *= max(.80, 1 - rho)
            matrix.append({"score": f"{h}-{a}", "home_goals": h, "away_goals": a, "probability": p})
    total = sum(x["probability"] for x in matrix) or 1
    for x in matrix:
        x["probability"] = round(x["probability"] / total * 100, 3)
    matrix.sort(key=lambda x: x["probability"], reverse=True)
    return matrix

def make_prediction(results, home, away, match_date):
    hh = team_history(results, home, match_date)
    ah = team_history(results, away, match_date)
    lh, la, sample = estimate_rates(hh, ah)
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
        "model": "ELVYS Poisson dynamique v3 — Open Matchday"
    }

def fixture_key(league, date, home, away):
    raw = "|".join([league, date, normalize_name(home), normalize_name(away)])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

def save_prediction(fid, kickoff, league, home, away, prediction):
    with db() as conn:
        conn.execute("""
        INSERT OR IGNORE INTO predictions
        (fixture_id,kickoff,league,home,away,prediction_json,created_at,settled)
        VALUES (?,?,?,?,?,?,?,0)
        """, (fid, kickoff, league, home, away, json.dumps(prediction), datetime.now(timezone.utc).isoformat()))

def settle_from_results(results):
    settled = 0
    with db() as conn:
        pending = conn.execute("SELECT fixture_id,kickoff,league,home,away FROM predictions WHERE settled=0").fetchall()
        for item in pending:
            match_date = (item["kickoff"] or "")[:10]
            for row in results:
                if (row.get("date") or "")[:10] != match_date:
                    continue
                if item["league"] != row.get("_league"):
                    continue
                if normalize_name(item["home"]) != normalize_name(row.get("home")):
                    continue
                if normalize_name(item["away"]) != normalize_name(row.get("away")):
                    continue
                score = valid_score(row)
                if score is not None:
                    conn.execute("UPDATE predictions SET home_goals=?,away_goals=?,settled=1 WHERE fixture_id=?",
                                 (score[0], score[1], item["fixture_id"]))
                    settled += 1
                break
    return settled

@app.get("/", response_class=HTMLResponse)
def home():
    return FileResponse("static/index.html")

@app.get("/health")
def health():
    return {"ok": True, "version": "3.0.0", "provider": "Open Matchday"}

@app.get("/api/status")
def status():
    try:
        fixture_paths, result_paths = data_tree()
        data_ok = True
        error = None
    except Exception as exc:
        fixture_paths, result_paths, data_ok, error = [], [], False, str(exc)[:200]
    return {
        "provider_configured": data_ok,
        "provider": "Open Matchday (CSV GitHub)",
        "competitions_available": max(len(fixture_paths), len(result_paths)),
        "sources": {
            "Open Matchday": "connected" if data_ok else "error",
            "Forebet": "not_connected",
            "FootballPredictions.net": "not_connected",
            "BettingClosed": "not_connected"
        },
        "model": "ELVYS Poisson dynamique v3",
        "history_matches_per_team": HISTORY_MATCHES,
        "database": "SQLite",
        "season": SEASON_CODE,
        "note": "Données Open Matchday actualisées quotidiennement; statistiques détaillées variables selon les compétitions.",
        "error": error
    }

@app.get("/api/competitions")
def competitions():
    try:
        fixture_paths, result_paths = data_tree()
        paths = sorted(set(fixture_paths + result_paths))
        return {"count": len(paths), "competitions": sorted(set(p.split("/")[1] for p in paths))}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Impossible de lire l'index Open Matchday: {str(exc)[:180]}")

@app.get("/api/fixtures")
def fixtures(date: Optional[str] = Query(default=None)):
    date = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    try:
        datetime.strptime(date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="Date invalide. Format attendu : AAAA-MM-JJ.")
    try:
        fixture_rows, result_rows, fixture_count, result_count, errors = all_data()
        settled = settle_from_results(result_rows)
        out = []
        for row in fixture_rows:
            match_date = (row.get("date") or "")[:10]
            if match_date != date:
                continue
            home_team, away_team = (row.get("home") or "").strip(), (row.get("away") or "").strip()
            if not home_team or not away_team:
                continue
            time_value = (row.get("time") or "").strip()
            kickoff = f"{match_date}T{time_value}:00+01:00" if len(time_value) == 5 else f"{match_date}T12:00:00+01:00"
            # Open Matchday documents kickoff times using a fixed CET-1 (UTC+1) convention.
            # Convert that timestamp to UTC before deciding whether kickoff has passed.
            try:
                kickoff_dt = datetime.fromisoformat(kickoff).astimezone(timezone.utc)
                if kickoff_dt <= datetime.now(timezone.utc):
                    continue
            except ValueError:
                pass
            league = row.get("_league", "Compétition inconnue")
            fid = fixture_key(league, match_date, home_team, away_team)
            prediction = make_prediction(result_rows, home_team, away_team, match_date)
            save_prediction(fid, kickoff, league, home_team, away_team, prediction)
            with db() as conn:
                saved = conn.execute("SELECT prediction_json,created_at FROM predictions WHERE fixture_id=?", (fid,)).fetchone()
            locked = json.loads(saved["prediction_json"])
            out.append({
                "id": fid, "time": kickoff, "status": "NS", "league": league,
                "home": home_team, "away": away_team,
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
            "date": date, "fixtures": out,
            "notice": "Source: open-matchday. Données mises à jour quotidiennement. Les pronostics sont enregistrés avant le coup d'envoi et ne sont pas écrasés. Les sites externes ne sont pas encore connectés.",
            "provider": "Open Matchday",
            "competitions_scanned": max(fixture_count, result_count),
            "settlement": {"settled_now": settled},
            "data_warnings": errors[:5]
        }
    except requests.RequestException as exc:
        log.exception("Open Matchday download failed")
        return {"date": date, "fixtures": [], "notice": "Impossible de télécharger les CSV Open Matchday.", "error": str(exc)[:200]}
    except Exception as exc:
        log.exception("Fixture processing failed")
        return {"date": date, "fixtures": [], "notice": "Erreur pendant l'analyse des rencontres.", "error": str(exc)[:200]}

@app.get("/api/performance")
def performance():
    with db() as conn:
        rows = conn.execute("SELECT prediction_json,home_goals,away_goals FROM predictions WHERE settled=1").fetchall()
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
        "warning": "Échantillon encore insuffisant" if n < 100 else "Mesure historique descriptive, sans garantie future."
    }

@app.post("/api/settle")
def settle():
    try:
        _, results, _, _, _ = all_data()
        return {"settled_now": settle_from_results(results)}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)[:200])
