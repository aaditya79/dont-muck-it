"""Web server: tables, hands, and moves.

Each table lives in a session with a random 128-bit ID. For now sessions
are kept in memory; saving them to Cloud Storage comes with the memory
feature.
"""

import secrets
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from poker import bots
from poker.engine import HUMAN, Table

ROOT = Path(__file__).parent
app = FastAPI(title="Don't Muck It")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

_sessions: dict[str, dict] = {}
_lock = threading.Lock()


class NewTable(BaseModel):
    bots: list[str] = Field(min_length=1, max_length=5)
    mode: str = Field("hint", pattern="^(hint|review)$")
    mystery: bool = False


class Move(BaseModel):
    action: str = Field(pattern="^(fold|check|call|raise)$")
    amount: int | None = None


def _session(sid: str) -> dict:
    with _lock:
        s = _sessions.get(sid)
    if not s:
        raise HTTPException(404, "No session found with that ID.")
    return s


def _play_bots(table: Table) -> list[dict]:
    """Bot moves one at a time, with the table as the player saw it after each."""
    steps = []
    while table.actor is not None and table.actor != HUMAN:
        event = table.bot_move()
        steps.append({"event": event, "view": table.view()})
    return steps


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/styles")
def styles():
    return [{"key": s.key, "label": s.label, "blurb": s.blurb} for s in bots.STYLES.values()]


@app.post("/api/table")
def new_table(req: NewTable):
    try:
        table = Table(req.bots, seed=secrets.randbits(32), mystery=req.mystery)
    except ValueError as e:
        raise HTTPException(400, str(e))
    sid = secrets.token_urlsafe(16)
    with _lock:
        _sessions[sid] = {"table": table, "mode": req.mode, "lock": threading.Lock()}
    return {"session_id": sid, "mode": req.mode, "view": table.view()}


@app.get("/api/table/{sid}")
def get_table(sid: str):
    s = _session(sid)
    return {"session_id": sid, "mode": s["mode"], "view": s["table"].view()}


@app.post("/api/table/{sid}/deal")
def deal(sid: str):
    s = _session(sid)
    with s["lock"]:
        table: Table = s["table"]
        try:
            table.start_hand()
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        start = table.view()
        steps = _play_bots(table)
        return {"start": start, "steps": steps, "view": table.view()}


@app.post("/api/table/{sid}/act")
def act(sid: str, move: Move):
    s = _session(sid)
    with s["lock"]:
        table: Table = s["table"]
        if table.actor != HUMAN:
            raise HTTPException(409, "It isn't your turn.")
        try:
            event = table.act(HUMAN, move.action, move.amount)
        except ValueError as e:
            raise HTTPException(400, str(e))
        first = {"event": event, "view": table.view()}
        steps = [first, *_play_bots(table)]
        return {"steps": steps, "view": table.view()}


@app.post("/api/table/{sid}/mode")
def set_mode(sid: str, body: dict):
    s = _session(sid)
    mode = body.get("mode")
    if mode not in ("hint", "review"):
        raise HTTPException(400, "Mode is hint or review.")
    s["mode"] = mode
    return {"mode": mode}
