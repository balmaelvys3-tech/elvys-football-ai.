import os, math, requests
from datetime import datetime, timezone
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

app=FastAPI(title="ELVYS FOOTBALL AI")
app.mount("/static", StaticFiles(directory="static"), name="static")

API_KEY=os.getenv("API_FOOTBALL_KEY","")
API_HOST="https://v3.football.api-sports.io"

def poisson(k, lam):
    return math.exp(-lam) * lam**k / math.factorial(k)

def forecast(home, away):
    # Baseline scoring rates; replace with team-specific historical estimates as history ingestion is added.
    lh, la = 1.35, 1.10
    scores=[]
    for h in range(7):
        for a in range(7):
            scores.append((h,a,poisson(h,lh)*poisson(a,la)))
    scores.sort(key=lambda x:x[2], reverse=True)
    return [{"score":f"{h}-{a}","probability":round(p*100,2)} for h,a,p in scores[:5]]

@app.get("/", response_class=HTMLResponse)
def home():
    return FileResponse("static/index.html")

@app.get("/api/status")
def status():
    return {"provider_configured":bool(API_KEY),"provider":"API-Football","sources":{"Forebet":"not_connected","FootballPredictions.net":"not_connected","BettingClosed":"not_connected"}}

@app.get("/api/fixtures")
def fixtures(date: str|None=None):
    date=date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if not API_KEY:
        return {"date":date,"fixtures":[],"notice":"Ajoutez API_FOOTBALL_KEY dans les variables d'environnement pour charger automatiquement les rencontres. Aucun match fictif n'est affiché."}
    try:
        r=requests.get(API_HOST+"/fixtures",headers={"x-apisports-key":API_KEY},params={"date":date},timeout=20)
        r.raise_for_status()
        rows=r.json().get("response",[])
        out=[]
        for row in rows:
            f=row["fixture"]; teams=row["teams"]; league=row["league"]
            out.append({"id":f["id"],"time":f["date"],"status":f["status"]["short"],"league":league["name"],
                        "home":teams["home"]["name"],"away":teams["away"]["name"],
                        "predictions":forecast(teams["home"]["name"],teams["away"]["name"])})
        return {"date":date,"fixtures":out,"notice":"Scores calculés par un modèle Poisson de base. Ils ne sont pas encore calibrés sur les historiques des équipes."}
    except Exception as e:
        return {"date":date,"fixtures":[],"notice":"Échec de récupération API. Vérifiez la clé et le quota du fournisseur.","error":str(e)[:180]}

@app.get("/health")
def health(): return {"ok":True}
