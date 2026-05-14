"""
PredictON - Football Prediction + Fantasy on TON
Backend API - FastAPI + SQLite
"""

import os, sqlite3, json, hmac, hashlib, httpx, asyncio
from datetime import datetime, timedelta
from urllib.parse import unquote, parse_qs
from pathlib import Path
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional
import uvicorn

# ── Config ────────────────────────────────────────────────────────────────────
BOT_TOKEN        = os.getenv("BOT_TOKEN", "")
OWNER_WALLET     = os.getenv("OWNER_WALLET", "UQCvimmPAInaVHWUGPMfLu06m7k62bZ27_Asyob6w9_N7Ykw")
ADMIN_PASSWORD   = os.getenv("ADMIN_PASSWORD", "predicton2026")
FOOTBALL_API_KEY = os.getenv("FOOTBALL_API_KEY", "b272a3ac5da34ba1995e4fc65e3c754d")
TONCENTER_KEY    = os.getenv("TONCENTER_KEY", "d983816713e7a20bef188837edc3f1696267b9a5513b1fa8f021d4c68380b857")
DB_PATH          = os.getenv("DB_PATH", "predicton.db")
PORT             = int(os.getenv("PORT", "8000"))

FOOTBALL_BASE    = "https://api.football-data.org/v4"
TONCENTER_BASE   = "https://toncenter.com/api/v2"
WC_CODE          = "WC"  # World Cup competition code

PLATFORM_FEE     = 0.05  # 5% on all pots
FANTASY_ENTRY    = 0.5   # TON
PRIZE_POOL_PCT   = 0.95  # 95% back to winners

# ── App ───────────────────────────────────────────────────────────────────────
app = FastAPI(title="PredictON", docs_url=None, redoc_url=None)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# ── DB ────────────────────────────────────────────────────────────────────────
def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        user_id      INTEGER PRIMARY KEY,
        username     TEXT DEFAULT 'player',
        ton_address  TEXT DEFAULT NULL,
        ton_balance  REAL DEFAULT 0.0,
        total_won    REAL DEFAULT 0.0,
        total_spent  REAL DEFAULT 0.0,
        predictions  INTEGER DEFAULT 0,
        correct      INTEGER DEFAULT 0,
        referred_by  INTEGER DEFAULT NULL,
        created_at   TEXT DEFAULT NULL
    );
    CREATE TABLE IF NOT EXISTS predictions (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id      INTEGER NOT NULL,
        match_id     INTEGER NOT NULL,
        pred_type    TEXT NOT NULL,  -- 'winner','score','scorer'
        pred_value   TEXT NOT NULL,  -- 'HOME','AWAY','DRAW' or '2-1' or 'Mbappe'
        stake_ton    REAL NOT NULL,
        tx_hash      TEXT DEFAULT NULL,
        status       TEXT DEFAULT 'pending', -- pending/won/lost
        payout       REAL DEFAULT 0.0,
        created_at   TEXT DEFAULT NULL
    );
    CREATE TABLE IF NOT EXISTS fantasy_teams (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id      INTEGER NOT NULL,
        players_json TEXT NOT NULL,  -- JSON array of player IDs
        total_points REAL DEFAULT 0.0,
        tx_hash      TEXT DEFAULT NULL,
        status       TEXT DEFAULT 'active',
        created_at   TEXT DEFAULT NULL
    );
    CREATE TABLE IF NOT EXISTS pvp_duels (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        challenger_id   INTEGER NOT NULL,
        opponent_id     INTEGER DEFAULT NULL,
        stake_ton       REAL NOT NULL,
        match_id        INTEGER NOT NULL,
        challenger_pred TEXT DEFAULT NULL,
        opponent_pred   TEXT DEFAULT NULL,
        winner_id       INTEGER DEFAULT NULL,
        status          TEXT DEFAULT 'open', -- open/active/finished
        tx_hash         TEXT DEFAULT NULL,
        created_at      TEXT DEFAULT NULL
    );
    CREATE TABLE IF NOT EXISTS matches_cache (
        match_id     INTEGER PRIMARY KEY,
        data_json    TEXT NOT NULL,
        updated_at   TEXT DEFAULT NULL
    );
    CREATE TABLE IF NOT EXISTS transactions (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id      INTEGER NOT NULL,
        type         TEXT NOT NULL,
        amount       REAL NOT NULL,
        fee          REAL DEFAULT 0.0,
        description  TEXT DEFAULT NULL,
        created_at   TEXT DEFAULT NULL
    );
    """)
    conn.commit()
    conn.close()

init_db()

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def now():
    return datetime.utcnow().isoformat()

def get_or_create_user(user_id: int, username: str = "player"):
    conn = db()
    row = conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
    if not row:
        conn.execute(
            "INSERT INTO users (user_id,username,created_at) VALUES(?,?,?)",
            (user_id, username, now())
        )
        conn.commit()
        row = conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
    conn.close()
    return dict(row)

def verify_initdata(init_data: str) -> dict:
    if not init_data or not BOT_TOKEN:
        return {"id": 0, "username": "player"}
    try:
        parsed = parse_qs(unquote(init_data))
        data_check = "\n".join(
            f"{k}={v[0]}" for k, v in sorted(parsed.items()) if k != "hash"
        )
        secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
        computed = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
        if computed != parsed.get("hash", [""])[0]:
            return {"id": 0, "username": "player"}
        return json.loads(parsed.get("user", ["{}"])[0])
    except:
        return {"id": 0, "username": "player"}

# ── Football API ──────────────────────────────────────────────────────────────
async def fetch_matches(competition: str = WC_CODE, season: int = 2026):
    """Fetch matches from football-data.org"""
    async with httpx.AsyncClient() as client:
        try:
            r = await client.get(
                f"{FOOTBALL_BASE}/competitions/{competition}/matches",
                headers={"X-Auth-Token": FOOTBALL_API_KEY},
                params={"season": season},
                timeout=10
            )
            if r.status_code == 200:
                return r.json().get("matches", [])
        except Exception as e:
            print(f"Football API error: {e}")
    return []

async def fetch_match(match_id: int):
    """Fetch single match"""
    async with httpx.AsyncClient() as client:
        try:
            r = await client.get(
                f"{FOOTBALL_BASE}/matches/{match_id}",
                headers={"X-Auth-Token": FOOTBALL_API_KEY},
                timeout=10
            )
            if r.status_code == 200:
                return r.json()
        except Exception as e:
            print(f"Match fetch error: {e}")
    return None

async def fetch_standings(competition: str = WC_CODE):
    """Fetch standings/groups"""
    async with httpx.AsyncClient() as client:
        try:
            r = await client.get(
                f"{FOOTBALL_BASE}/competitions/{competition}/standings",
                headers={"X-Auth-Token": FOOTBALL_API_KEY},
                timeout=10
            )
            if r.status_code == 200:
                return r.json()
        except Exception as e:
            print(f"Standings fetch error: {e}")
    return None

# ── TON verify ────────────────────────────────────────────────────────────────
async def verify_ton_payment(nano_amount: int, tolerance: int = 5_000_000) -> bool:
    """Verify TON payment on blockchain"""
    async with httpx.AsyncClient() as client:
        try:
            r = await client.get(
                f"{TONCENTER_BASE}/getTransactions",
                params={
                    "address": OWNER_WALLET,
                    "limit": 20,
                    "api_key": TONCENTER_KEY
                },
                timeout=10
            )
            if r.status_code == 200:
                data = r.json()
                if data.get("ok") and data.get("result"):
                    current = int(datetime.utcnow().timestamp())
                    for tx in data["result"]:
                        val = int(tx.get("in_msg", {}).get("value", 0))
                        age = current - tx.get("utime", 0)
                        if abs(val - nano_amount) <= tolerance and age < 600:
                            return True
        except Exception as e:
            print(f"TON verify error: {e}")
    return False

# ── Models ────────────────────────────────────────────────────────────────────
class PredictionCreate(BaseModel):
    match_id: int
    pred_type: str   # winner / score / scorer
    pred_value: str  # HOME/AWAY/DRAW / "2-1" / "Mbappe"
    stake_ton: float
    tx_hash: Optional[str] = None

class FantasyCreate(BaseModel):
    players: list  # list of player IDs/names
    tx_hash: Optional[str] = None

class DuelCreate(BaseModel):
    match_id: int
    stake_ton: float
    pred_value: str
    tx_hash: Optional[str] = None

class WalletConnect(BaseModel):
    ton_address: str

class VerifyPayment(BaseModel):
    nano_amount: int

# ── Routes ────────────────────────────────────────────────────────────────────

@app.get("/api/user")
async def get_user(x_telegram_initdata: Optional[str] = Header(None)):
    u = verify_initdata(x_telegram_initdata or "")
    user = get_or_create_user(u.get("id", 0), u.get("username", "player"))
    conn = db()
    preds = conn.execute(
        "SELECT COUNT(*) as c, SUM(CASE WHEN status='won' THEN 1 ELSE 0 END) as w "
        "FROM predictions WHERE user_id=?", (user["user_id"],)
    ).fetchone()
    txs = conn.execute(
        "SELECT * FROM transactions WHERE user_id=? ORDER BY created_at DESC LIMIT 10",
        (user["user_id"],)
    ).fetchall()
    fantasy = conn.execute(
        "SELECT * FROM fantasy_teams WHERE user_id=? AND status='active'",
        (user["user_id"],)
    ).fetchone()
    conn.close()
    return {
        **user,
        "total_predictions": preds["c"] or 0,
        "correct_predictions": preds["w"] or 0,
        "accuracy": round((preds["w"] or 0) / max(preds["c"] or 1, 1) * 100, 1),
        "transactions": [dict(t) for t in txs],
        "has_fantasy": fantasy is not None,
        "fantasy": dict(fantasy) if fantasy else None
    }

@app.post("/api/wallet/connect")
async def connect_wallet(body: WalletConnect, x_telegram_initdata: Optional[str] = Header(None)):
    u = verify_initdata(x_telegram_initdata or "")
    uid = u.get("id", 0)
    conn = db()
    conn.execute("UPDATE users SET ton_address=? WHERE user_id=?", (body.ton_address, uid))
    conn.commit()
    conn.close()
    return {"success": True}

@app.get("/api/matches")
async def get_matches(status: str = "SCHEDULED"):
    """Get upcoming or live matches"""
    matches = await fetch_matches()
    if not matches:
        # Return demo data if API unavailable
        return {"matches": get_demo_matches(), "source": "demo"}

    filtered = []
    for m in matches:
        filtered.append({
            "id": m["id"],
            "status": m["status"],
            "utcDate": m["utcDate"],
            "homeTeam": m["homeTeam"],
            "awayTeam": m["awayTeam"],
            "score": m.get("score", {}),
            "stage": m.get("stage", ""),
            "group": m.get("group", ""),
        })
    return {"matches": filtered, "source": "live"}

@app.get("/api/matches/upcoming")
async def get_upcoming():
    """Get next 5 upcoming matches"""
    matches = await fetch_matches()
    if not matches:
        return {"matches": get_demo_matches()[:5]}

    now_dt = datetime.utcnow()
    upcoming = [
        m for m in matches
        if m["status"] in ("SCHEDULED", "TIMED")
        and datetime.fromisoformat(m["utcDate"].replace("Z", "")) > now_dt
    ]
    upcoming.sort(key=lambda x: x["utcDate"])
    return {"matches": upcoming[:10]}

@app.get("/api/matches/live")
async def get_live():
    """Get currently live matches"""
    matches = await fetch_matches()
    live = [m for m in matches if m["status"] in ("IN_PLAY", "PAUSED", "HALFTIME")]
    return {"matches": live}

@app.post("/api/predict")
async def create_prediction(body: PredictionCreate, x_telegram_initdata: Optional[str] = Header(None)):
    u = verify_initdata(x_telegram_initdata or "")
    uid = u.get("id", 0)

    if body.stake_ton < 0.01:
        raise HTTPException(400, "Minimum stake: 0.01 TON")
    if body.pred_type not in ("winner", "score", "scorer"):
        raise HTTPException(400, "Invalid prediction type")

    conn = db()
    existing = conn.execute(
        "SELECT id FROM predictions WHERE user_id=? AND match_id=? AND pred_type=?",
        (uid, body.match_id, body.pred_type)
    ).fetchone()
    if existing:
        conn.close()
        raise HTTPException(400, "Already predicted this match")

    conn.execute(
        "INSERT INTO predictions (user_id,match_id,pred_type,pred_value,stake_ton,tx_hash,status,created_at) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (uid, body.match_id, body.pred_type, body.pred_value, body.stake_ton, body.tx_hash, "pending", now())
    )
    fee = round(body.stake_ton * PLATFORM_FEE, 6)
    conn.execute(
        "INSERT INTO transactions (user_id,type,amount,fee,description,created_at) VALUES(?,?,?,?,?,?)",
        (uid, "prediction", -body.stake_ton, fee, f"Predicted {body.pred_value} on match {body.match_id}", now())
    )
    conn.commit()
    conn.close()
    return {"success": True, "message": "Prediction placed!"}

@app.post("/api/predict/verify")
async def verify_prediction_payment(body: VerifyPayment, x_telegram_initdata: Optional[str] = Header(None)):
    verified = await verify_ton_payment(body.nano_amount)
    return {"verified": verified}

@app.get("/api/predictions/my")
async def my_predictions(x_telegram_initdata: Optional[str] = Header(None)):
    u = verify_initdata(x_telegram_initdata or "")
    uid = u.get("id", 0)
    conn = db()
    preds = conn.execute(
        "SELECT * FROM predictions WHERE user_id=? ORDER BY created_at DESC LIMIT 20",
        (uid,)
    ).fetchall()
    conn.close()
    return [dict(p) for p in preds]

@app.post("/api/fantasy/create")
async def create_fantasy(body: FantasyCreate, x_telegram_initdata: Optional[str] = Header(None)):
    u = verify_initdata(x_telegram_initdata or "")
    uid = u.get("id", 0)

    if len(body.players) < 5 or len(body.players) > 11:
        raise HTTPException(400, "Select 5-11 players")

    conn = db()
    existing = conn.execute(
        "SELECT id FROM fantasy_teams WHERE user_id=? AND status='active'", (uid,)
    ).fetchone()
    if existing:
        conn.close()
        raise HTTPException(400, "You already have an active fantasy team")

    conn.execute(
        "INSERT INTO fantasy_teams (user_id,players_json,tx_hash,status,created_at) VALUES(?,?,?,?,?)",
        (uid, json.dumps(body.players), body.tx_hash, "active", now())
    )
    fee = round(FANTASY_ENTRY * PLATFORM_FEE, 6)
    conn.execute(
        "INSERT INTO transactions (user_id,type,amount,fee,description,created_at) VALUES(?,?,?,?,?,?)",
        (uid, "fantasy_entry", -FANTASY_ENTRY, fee, "Fantasy team created", now())
    )
    conn.commit()
    conn.close()
    return {"success": True, "message": "Fantasy team created!"}

@app.get("/api/fantasy/leaderboard")
async def fantasy_leaderboard():
    conn = db()
    rows = conn.execute(
        "SELECT ft.*, u.username FROM fantasy_teams ft "
        "JOIN users u ON ft.user_id=u.user_id "
        "WHERE ft.status='active' "
        "ORDER BY ft.total_points DESC LIMIT 50"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]

@app.post("/api/duel/create")
async def create_duel(body: DuelCreate, x_telegram_initdata: Optional[str] = Header(None)):
    u = verify_initdata(x_telegram_initdata or "")
    uid = u.get("id", 0)

    if body.stake_ton < 0.05:
        raise HTTPException(400, "Minimum duel stake: 0.05 TON")

    conn = db()
    duel_id = conn.execute(
        "INSERT INTO pvp_duels (challenger_id,match_id,stake_ton,challenger_pred,status,tx_hash,created_at) "
        "VALUES(?,?,?,?,?,?,?)",
        (uid, body.match_id, body.stake_ton, body.pred_value, "open", body.tx_hash, now())
    ).lastrowid
    conn.commit()
    conn.close()
    return {"success": True, "duel_id": duel_id, "message": "Duel created! Share with a friend."}

@app.post("/api/duel/{duel_id}/accept")
async def accept_duel(duel_id: int, body: DuelCreate, x_telegram_initdata: Optional[str] = Header(None)):
    u = verify_initdata(x_telegram_initdata or "")
    uid = u.get("id", 0)

    conn = db()
    duel = conn.execute("SELECT * FROM pvp_duels WHERE id=?", (duel_id,)).fetchone()
    if not duel:
        conn.close()
        raise HTTPException(404, "Duel not found")
    if duel["status"] != "open":
        conn.close()
        raise HTTPException(400, "Duel already accepted")
    if duel["challenger_id"] == uid:
        conn.close()
        raise HTTPException(400, "Cannot accept your own duel")

    conn.execute(
        "UPDATE pvp_duels SET opponent_id=?, opponent_pred=?, status='active' WHERE id=?",
        (uid, body.pred_value, duel_id)
    )
    conn.commit()
    conn.close()
    return {"success": True, "message": "Duel accepted! May the best predictor win!"}

@app.get("/api/duel/open")
async def open_duels():
    conn = db()
    duels = conn.execute(
        "SELECT d.*, u.username as challenger_name FROM pvp_duels d "
        "JOIN users u ON d.challenger_id=u.user_id "
        "WHERE d.status='open' ORDER BY d.created_at DESC LIMIT 20"
    ).fetchall()
    conn.close()
    return [dict(d) for d in duels]

@app.get("/api/leaderboard")
async def leaderboard():
    conn = db()
    rows = conn.execute(
        "SELECT user_id, username, total_won, predictions, correct, ton_address "
        "FROM users ORDER BY total_won DESC LIMIT 50"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]

@app.get("/api/stats")
async def platform_stats():
    conn = db()
    users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    predictions = conn.execute("SELECT COUNT(*) FROM predictions").fetchone()[0]
    total_staked = conn.execute("SELECT COALESCE(SUM(stake_ton),0) FROM predictions").fetchone()[0]
    conn.close()
    return {
        "total_users": users,
        "total_predictions": predictions,
        "total_staked_ton": round(total_staked, 2),
        "world_cup_start": "2026-06-11",
        "world_cup_final": "2026-07-19",
        "total_matches": 104
    }

# ── Admin ─────────────────────────────────────────────────────────────────────
@app.get("/api/admin/stats")
async def admin_stats(x_admin_key: Optional[str] = Header(None)):
    if x_admin_key != ADMIN_PASSWORD:
        raise HTTPException(403, "Denied")
    conn = db()
    stats = {
        "users": conn.execute("SELECT COUNT(*) FROM users").fetchone()[0],
        "predictions": conn.execute("SELECT COUNT(*) FROM predictions").fetchone()[0],
        "total_fees": conn.execute("SELECT COALESCE(SUM(fee),0) FROM transactions").fetchone()[0],
        "fantasy_teams": conn.execute("SELECT COUNT(*) FROM fantasy_teams").fetchone()[0],
        "duels": conn.execute("SELECT COUNT(*) FROM pvp_duels").fetchone()[0],
        "owner_wallet": OWNER_WALLET,
    }
    conn.close()
    return stats

# ── Demo data (when API unavailable) ─────────────────────────────────────────
def get_demo_matches():
    return [
        {"id": 1001, "status": "SCHEDULED", "utcDate": "2026-06-11T20:00:00Z",
         "homeTeam": {"name": "Mexico", "crest": "🇲🇽"},
         "awayTeam": {"name": "South Africa", "crest": "🇿🇦"},
         "stage": "GROUP_STAGE", "group": "Group A"},
        {"id": 1002, "status": "SCHEDULED", "utcDate": "2026-06-12T01:00:00Z",
         "homeTeam": {"name": "Canada", "crest": "🇨🇦"},
         "awayTeam": {"name": "Bosnia Herzegovina", "crest": "🇧🇦"},
         "stage": "GROUP_STAGE", "group": "Group B"},
        {"id": 1003, "status": "SCHEDULED", "utcDate": "2026-06-12T02:00:00Z",
         "homeTeam": {"name": "USA", "crest": "🇺🇸"},
         "awayTeam": {"name": "Paraguay", "crest": "🇵🇾"},
         "stage": "GROUP_STAGE", "group": "Group C"},
        {"id": 1004, "status": "SCHEDULED", "utcDate": "2026-06-13T20:00:00Z",
         "homeTeam": {"name": "France", "crest": "🇫🇷"},
         "awayTeam": {"name": "Argentina", "crest": "🇦🇷"},
         "stage": "GROUP_STAGE", "group": "Group D"},
        {"id": 1005, "status": "SCHEDULED", "utcDate": "2026-06-14T17:00:00Z",
         "homeTeam": {"name": "Brazil", "crest": "🇧🇷"},
         "awayTeam": {"name": "Germany", "crest": "🇩🇪"},
         "stage": "GROUP_STAGE", "group": "Group E"},
    ]

# ── Frontend ──────────────────────────────────────────────────────────────────
frontend_path = Path(__file__).parent.parent / "frontend"

@app.get("/", response_class=HTMLResponse)
async def serve_frontend():
    index = frontend_path / "index.html"
    if index.exists():
        headers = {
            "Content-Security-Policy": "default-src * data: blob: 'unsafe-inline' 'unsafe-eval'; connect-src *;",
            "Access-Control-Allow-Origin": "*",
        }
        return HTMLResponse(index.read_text(), headers=headers)
    return HTMLResponse("<h1>PredictON - Coming Soon</h1>")

@app.get("/privacy", response_class=HTMLResponse)
async def privacy():
    p = frontend_path / "privacy.html"
    return HTMLResponse(p.read_text() if p.exists() else "<h1>Privacy Policy</h1>")

@app.get("/health")
async def health():
    return {"status": "ok", "app": "PredictON", "version": "1.0", "wc2026": "June 11 - July 19"}

if __name__ == "__main__":
    uvicorn.run("app:app", host="0.0.0.0", port=PORT, reload=False)
