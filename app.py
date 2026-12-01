"""Web server: tables, hands, moves, and the coach.

Each table lives in a session with a random 128-bit ID. For now sessions
are kept in memory; saving them to Cloud Storage comes with the memory
feature.

The coach is slow next to the table (seconds, not milliseconds), so it
never blocks a move. When the bots finish and it's the player's turn,
the server solves the spot and, in Hint mode, starts the coach right
away as a background task. The page shows the bots' moves one by one
while the coach works, then collects the answer from /coach/hint.
In Review mode the same happens after the player's move, for /coach/review.

Questions typed into the chat box go to /ask. A gate in code refuses
off-topic and rule-changing messages before any model is called.
"""

import asyncio
import secrets
from dataclasses import asdict, dataclass, field
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import coach
from poker import bots, spot
from poker.engine import HUMAN, Table

ROOT = Path(__file__).parent
COACH_WAIT_SECONDS = 90
app = FastAPI(title="Don't Muck It")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


@dataclass
class Session:
    table: Table
    mode: str                                    # 'hint' or 'review'
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    solved: spot.Spot | None = None              # the decision in front of the player, solved
    decisions: list[spot.Decision] = field(default_factory=list)  # every move the player made, graded
    tasks: dict[str, asyncio.Task] = field(default_factory=dict)  # 'hint' and 'review' coach runs
    turns: list[dict] = field(default_factory=list)               # one record per finished coach run
    asking: bool = False                                          # one question at a time


_sessions: dict[str, Session] = {}


class NewTable(BaseModel):
    bots: list[str] = Field(min_length=1, max_length=5)
    mode: str = Field("hint", pattern="^(hint|review)$")
    mystery: bool = False


class Move(BaseModel):
    action: str = Field(pattern="^(fold|check|call|raise)$")
    amount: int | None = None


class Question(BaseModel):
    question: str = Field(max_length=2000)


class Mode(BaseModel):
    mode: str = Field(pattern="^(hint|review)$")


def _session(sid: str) -> Session:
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


# ---- the coach in the background -------------------------------------------------------

def _start_coach(s: Session, kind: str, sp: spot.Spot) -> None:
    """Start a coach run for this spot, replacing any older run of the same kind."""
    _stop_coach(s, kind)
    task = asyncio.create_task(coach.advise(sp, kind))

    def keep_record(done: asyncio.Task) -> None:
        if not done.cancelled() and not done.exception():
            s.turns.append(done.result().record())

    task.add_done_callback(keep_record)
    s.tasks[kind] = task


def _stop_coach(s: Session, kind: str) -> None:
    task = s.tasks.pop(kind, None)
    if task and not task.done():
        task.cancel()  # the spot has passed: don't pay for an answer nobody will read


async def _open_turn(s: Session) -> None:
    """If it's the player's turn, solve the spot and (in Hint mode) get the coach going."""
    s.solved = None
    if s.table.actor == HUMAN:
        s.solved = await asyncio.to_thread(spot.build, s.table, s.decisions)
        if s.mode == "hint":
            _start_coach(s, "hint", s.solved)


def _state(sid: str, s: Session, **extra) -> dict:
    return {"session_id": sid, "mode": s.mode, "view": s.table.view(),
            "coach_pending": [k for k, t in s.tasks.items() if not t.done()], **extra}


def _coach_json(kind: str, c: coach.Coaching) -> dict:
    return {
        "kind": kind, "hand": c.info.get("hand"), "street": c.info.get("street"),
        "status": c.status, "move": c.move, "raise_to_bb": c.raise_to_bb,
        "headline": c.headline, "claims": [claim.model_dump() for claim in c.claims],
        "queries": [{"id": q.id, "sql": q.sql, "rows": len(q.rows), "refused": q.refused, "error": q.error}
                    for q in c.queries],
        "blocked": [[{"reason": p.reason, "detail": p.detail} for p in answer] for answer in c.blocked],
        "model": c.info["model"], "effort": c.info["effort"], "route": c.info["route"],
        "seconds": c.info["seconds"],
    }


# ---- routes ----------------------------------------------------------------------------

@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/styles")
def styles():
    return [{"key": s.key, "label": s.label, "blurb": s.blurb} for s in bots.STYLES.values()]


@app.post("/api/table")
async def new_table(req: NewTable):
    try:
        table = Table(req.bots, seed=secrets.randbits(32), mystery=req.mystery)
    except ValueError as e:
        raise HTTPException(400, str(e))
    sid = secrets.token_urlsafe(16)
    _sessions[sid] = Session(table, req.mode)
    return _state(sid, _sessions[sid])


@app.get("/api/table/{sid}")
async def get_table(sid: str):
    return _state(sid, _session(sid))


@app.post("/api/table/{sid}/deal")
async def deal(sid: str):
    s = _session(sid)
    async with s.lock:
        try:
            s.table.start_hand()
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        start = s.table.view()
        steps = _play_bots(s.table)
        await _open_turn(s)
        return _state(sid, s, start=start, steps=steps)


@app.post("/api/table/{sid}/act")
async def act(sid: str, move: Move):
    s = _session(sid)
    async with s.lock:
        if s.table.actor != HUMAN:
            raise HTTPException(409, "It isn't your turn.")
        solved = s.solved or await asyncio.to_thread(spot.build, s.table, s.decisions)
        try:
            event = s.table.act(HUMAN, move.action, move.amount)
        except ValueError as e:
            raise HTTPException(400, str(e))
        _stop_coach(s, "hint")
        graded = solved.grade(move.action, move.amount)  # code grades every move, in either mode
        s.decisions.append(graded)
        if s.mode == "review":
            _start_coach(s, "review", solved)
        steps = [{"event": event, "view": s.table.view()}, *_play_bots(s.table)]
        await _open_turn(s)
        return _state(sid, s, steps=steps, graded=asdict(graded))


@app.post("/api/table/{sid}/mode")
async def set_mode(sid: str, body: Mode):
    s = _session(sid)
    async with s.lock:
        s.mode = body.mode
        if s.mode == "hint" and s.solved and s.table.actor == HUMAN and "hint" not in s.tasks:
            _start_coach(s, "hint", s.solved)
        if s.mode == "review":
            _stop_coach(s, "hint")
        return _state(sid, s)


@app.get("/api/table/{sid}/coach/{kind}")
async def get_coach(sid: str, kind: str):
    """Wait for the coach run that was started in the background, and return what it said."""
    s = _session(sid)
    task = s.tasks.get(kind)
    if task is None:
        raise HTTPException(404, "The coach has nothing to say right now.")
    try:
        result = await asyncio.wait_for(asyncio.shield(task), COACH_WAIT_SECONDS)
    except asyncio.TimeoutError:
        raise HTTPException(504, "The coach is taking too long. Try again in a moment.")
    except asyncio.CancelledError:
        if not task.cancelled():
            raise  # the request itself was dropped
        raise HTTPException(409, "That spot has passed.")
    return _coach_json(kind, result)


@app.post("/api/table/{sid}/ask")
async def ask(sid: str, body: Question):
    """Answer a question about the session. Same SQL tool and flow guard as the hints."""
    s = _session(sid)
    if s.asking:
        raise HTTPException(429, "One question at a time. The coach is still answering the last one.")
    s.asking = True
    try:
        solved = s.solved if s.table.actor == HUMAN else None
        con = solved.con if solved else await asyncio.to_thread(spot.session_database, s.table, s.decisions)
        players = "; ".join(
            f"{seat['name']} (seat {seat['seat']}" + (f", {seat['style']}" if seat["style"] else "") + ")"
            for seat in s.table.view()["seats"])
        result = await coach.answer_question(con, body.question, players, solved)
        s.turns.append(result.record())
        return _coach_json("ask", result)
    finally:
        s.asking = False


@app.get("/api/table/{sid}/turns")
async def turns(sid: str):
    """One record per coach run: which model, how long, and what the flow guard blocked."""
    return _session(sid).turns
