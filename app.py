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

After every hand the session is saved (storage.py), so a table survives a
server restart and the player's leaks carry over to their next session.
"""

import asyncio
import logging
import threading
import os
import re
import secrets
import time
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import badges
import caps
import coach
import leaks
import scout
import storage
import tracing
from poker import bots, spot, strength
from poker.engine import BOT_NAMES, HUMAN, Table, bot_names

ROOT = Path(__file__).parent
COACH_WAIT_SECONDS = 90
MEMORY_SESSIONS = 30  # earlier sessions read for a player's memory
FILM_EVERY = 12       # hands between film studies
FILM_MIN_DECISIONS = 4  # a stretch with fewer decisions than this isn't worth a study
log = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    tracing.setup()  # on only when the Langfuse keys are set
    yield
    tracing.shutdown()


app = FastAPI(title="Don't Muck It", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


@dataclass
class Session:
    table: Table
    mode: str                                    # 'hint' or 'review'
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    solved: spot.Spot | None = None              # the decision in front of the player, solved
    decisions: list[spot.Decision] = field(default_factory=list)  # every move the player made, graded
    tasks: dict[str, asyncio.Task] = field(default_factory=dict)  # coach runs, by 'hint:3' or 'review:3'
    tickets: dict[str, coach.Ticket] = field(default_factory=dict)  # their places in the queue for a model slot
    explained: dict[str, dict] = field(default_factory=dict)      # what each finished run said, same keys
    log: list[dict] = field(default_factory=list)                 # the hand log: one entry per hand
    turns: list[dict] = field(default_factory=list)               # one record per finished coach run
    asking: bool = False                                          # one question at a time
    sid: str = ""
    player: str = ""                                              # random ID kept by the player's browser
    memory: list[dict] = field(default_factory=list)              # leaks from this player's earlier sessions
    earlier: list[dict] = field(default_factory=list)             # summaries of this player's earlier sessions
    badges: set = field(default_factory=set)                      # badges the page has been told about
    saves: set = field(default_factory=set)                       # saves still being written
    unsaved: tuple | None = None                                  # the newest save waiting to be written
    reads: dict = field(default_factory=dict)                     # mystery tables: the Scout's read per seat
    log_missing: bool = False                                     # restored from a save that predates the hand log
    scouting: asyncio.Task | None = None                          # a Scout run in progress
    filmed: int = 0                                               # last hand a film study has covered
    filming: asyncio.Task | None = None                           # a film study in progress
    film_hands: tuple | None = None                               # the hands it covers, while it runs
    film_retried: bool = False                                    # a failed study gets one more try
    inbox: int = 0                                                # notes in this player's inbox
    challenge: str | None = None                                  # the challenge this table belongs to
    nickname: str = ""                                            # shown on the challenge's results


_sessions: dict[str, Session] = {}
SESSION_ID = re.compile(r"[A-Za-z0-9_-]{16,64}")  # checked before an ID is used as a storage key


class NewTable(BaseModel):
    bots: list[str] = Field(min_length=1, max_length=5)
    mode: str = Field("hint", pattern="^(hint|review)$")
    mystery: bool = False
    player_id: str | None = Field(None, pattern="^[A-Za-z0-9_-]{16,64}$")
    challenge: str | None = Field(None, pattern="^[A-Za-z0-9_-]{8,32}$")  # play a challenge: its bots and deals
    nickname: str | None = Field(None, max_length=20)


class NewChallenge(BaseModel):
    bots: list[str] = Field(default_factory=list, max_length=5)
    mystery: bool = False
    session: str | None = None  # make it from this table's lineup (the page doesn't know a mystery table's styles)


class Move(BaseModel):
    action: str = Field(pattern="^(fold|check|call|raise)$")
    amount: int | None = None


class Question(BaseModel):
    question: str = Field(max_length=2000)


LOG_SINCE = "December 2, 2026"  # sessions saved before this version went live have no hand log


class Mode(BaseModel):
    mode: str = Field(pattern="^(hint|review)$")


def _session(sid: str) -> Session:
    s = _sessions.get(sid)
    if not s and SESSION_ID.fullmatch(sid):  # not in this server's memory: it may have been saved
        doc = storage.open_store().get(f"sessions/{sid}.json")
        if doc:
            earlier = _earlier(doc["player"], sid)
            s = _sessions[sid] = Session(
                Table.restore(doc["table"]), doc["mode"], sid=sid, player=doc["player"],
                decisions=[spot.Decision(**d) for d in doc["decisions"]], turns=doc["turns"],
                memory=_memory(earlier), earlier=earlier,
                reads={int(seat): r for seat, r in doc.get("reads", {}).items()},
                log=doc.get("log", []), explained=doc.get("explained", {}),
                log_missing="log" not in doc and bool(doc["table"]["hands"]),
                filmed=doc.get("filmed", 0), inbox=len(_inbox(doc["player"])),
                challenge=doc.get("challenge"), nickname=doc.get("nickname", ""))
            s.badges = _earned(s)  # already earned: no "new badge" note for these
    if not s:
        raise HTTPException(404, "No session found with that ID.")
    return s


# ---- saving, and memory across sessions ------------------------------------------------

def _earlier(player: str, but_not: str) -> list[dict]:
    """Summaries of this player's earlier sessions, oldest first."""
    store = storage.open_store()
    keys = [k for k in store.keys(f"players/{player}/") if not k.endswith(f"/{but_not}.json")]
    docs = [store.get(k) for k in keys]
    return sorted((d for d in docs if d), key=lambda d: d["saved_at"])


def _memory(earlier: list[dict]) -> list[dict]:
    """Leaks from the player's most recent earlier sessions, added up."""
    return leaks.merge([d["leaks"] for d in earlier[-MEMORY_SESSIONS:]])


def _results_bb(table: Table) -> list[float]:
    return [spot.bb(h.result["payoffs"][HUMAN]) for h in table.history if h.result]


def _measures(s: Session) -> dict:
    return badges.measure([asdict(d) for d in s.decisions], _results_bb(s.table),
                          len(s.table.seats) - 1, s.table.mystery, s.memory)


def _earned(s: Session) -> set[str]:
    return badges.earned(s.earlier, _measures(s))


def _summary(s: Session, saved_at: float) -> dict:
    """What later sessions need from this one: its leaks, its totals, and its badge measures."""
    decisions, results, measures = [asdict(d) for d in s.decisions], _results_bb(s.table), _measures(s)
    return {"session_id": s.sid, "saved_at": saved_at, "hands": len(results),
            "decisions": len(decisions), "leaks": leaks.summarize(decisions),
            "best_moves": sum(d["bb_lost"] <= leaks.MIN_BB for d in decisions),
            "bb_lost": round(sum(d["bb_lost"] for d in decisions), 2), "result_bb": round(sum(results), 2),
            "bots": len(s.table.seats) - 1, "mystery": s.table.mystery, "mode": s.mode,
            "measures": measures, "badges": badges.session_badges(measures)}


def _save(s: Session) -> None:
    """Write the session (to restore it) and its leaks (for the player's later sessions).

    The documents are built now; the writing happens in a thread so no move waits for it.
    """
    decisions = [asdict(d) for d in s.decisions]
    session = {"session_id": s.sid, "player": s.player, "saved_at": time.time(), "mode": s.mode,
               "table": s.table.snapshot(), "decisions": decisions, "turns": s.turns,
               "reads": {str(seat): r for seat, r in s.reads.items()}, "filmed": s.filmed,
               "challenge": s.challenge, "nickname": s.nickname,
               # only finished hands: the table itself is saved between hands, and the log must match it
               "log": [dict(h, steps=list(h["steps"])) for h in s.log if h.get("result")], "explained": dict(s.explained)}
    summary = _summary(s, session["saved_at"])

    def write(session: dict, summary: dict) -> None:
        try:
            store = storage.open_store()
            store.put(f"sessions/{s.sid}.json", session)
            store.put(f"players/{s.player}/{s.sid}.json", summary)
        except Exception:  # a failed save must never break the game
            log.exception("Could not save session %s", s.sid)

    async def writer() -> None:  # one writer per session, so two saves never overlap or land out of order
        while s.unsaved:
            docs, s.unsaved = s.unsaved, None
            await asyncio.to_thread(write, *docs)

    s.unsaved = (session, summary)  # only the newest waiting save is worth writing
    if all(t.done() for t in s.saves):
        task = asyncio.create_task(writer())
        s.saves.add(task)
        task.add_done_callback(s.saves.discard)


def _view(table: Table) -> dict:
    """The table as the player sees it. At a showdown each shown hand also gets its name and its best five cards."""
    view = table.view()
    if view["result"] and view["result"].get("showdown") and len(view["board"]) == 5:
        for seat in view["seats"]:
            if seat["cards"] and not seat["folded"]:
                seat["made"] = {"label": strength.hand_label(seat["cards"], view["board"]),
                                "five": strength.best_five(seat["cards"], view["board"])}
    return view


def _play_bots(table: Table) -> list[dict]:
    """Bot moves one at a time, with the table as the player saw it after each."""
    steps = []
    while table.actor is not None and table.actor != HUMAN:
        event = table.bot_move()
        steps.append({"event": event, "view": _view(table)})
    return steps


# ---- the coach in the background -------------------------------------------------------

def _start_coach(s: Session, kind: str, sp: spot.Spot, n: int) -> None:
    """Start a coach run about the player's decision number `n` (0 is their first of the session).

    The run is kept even if the player moves on before it finishes: what it says belongs to
    that move, and the hand log shows it there.
    """
    key = f"{kind}:{n}"
    ticket = coach.Ticket(coach.PRIORITY[kind])
    task = asyncio.create_task(coach.advise(sp, kind, session_id=s.sid, visitor=s.player, ticket=ticket))

    def keep(done: asyncio.Task) -> None:
        s.tasks.pop(key, None)
        s.tickets.pop(key, None)
        if done.cancelled():
            return
        if isinstance(done.exception(), coach.CoachDropped):  # the player moved on before a model was free
            s.explained[key] = _moved_on(kind)
            if s.table.hand and s.table.hand.result:
                _save(s)
            return
        if done.exception():
            logging.getLogger("coach").error("coach run %s failed: %r", key, done.exception())
            return
        s.turns.append(done.result().record())
        s.explained[key] = _coach_json(kind, done.result())
        if s.table.hand and s.table.hand.result:
            _save(s)  # the hand was saved before this arrived: save again so a restore has it

    task.add_done_callback(keep)
    s.tasks[key] = task
    s.tickets[key] = ticket


def _drop_earlier(s: Session, n: int) -> None:
    """The player just made decision `n`: runs for the moves before it give up their place in the queue
    for a model slot. One that is already running, or that finds a slot free, still finishes."""
    for key, ticket in list(s.tickets.items()):
        kind, m = key.split(":")
        if int(m) < n or key == f"hint:{n}":
            coach.drop_ticket(ticket)


def _moved_on(kind: str) -> dict:
    """What the hand log shows for a run that was dropped before it started."""
    return {"kind": kind, "hand": None, "street": None, "status": "skipped", "move": None, "raise_to_bb": None,
            "headline": f"No {kind}: you moved on.", "note": None, "claims": [], "queries": [], "blocked": [],
            "model": None, "effort": None, "route": None, "seconds": 0, "notice": None}


def _stop_coach(s: Session, kind: str, n: int) -> None:
    """Only for a hint the player switched off by changing mode."""
    task = s.tasks.pop(f"{kind}:{n}", None)
    if task and not task.done():
        task.cancel()


def _chips(view: dict) -> dict:
    """Where the chips are in one view of the table: what a replay of the hand needs for each step."""
    return {"stacks": [x["stack"] for x in view["seats"]], "bets": [x["bet"] for x in view["seats"]], "pot": view["pot"]}


def _log_steps(s: Session, steps: list[dict], n: int | None = None) -> None:
    """Add moves to the current hand's log entry. `n` marks the player's own move with its decision number."""
    entry = s.log[-1]
    for i, step in enumerate(steps):
        entry["steps"].append({"event": step["event"], "board": step["view"]["board"], **_chips(step["view"]),
                               **({"n": n} if n is not None and i == 0 else {})})


async def _open_turn(s: Session) -> None:
    """If it's the player's turn, solve the spot and (in Hint mode) get the coach going."""
    s.solved = None
    if s.table.actor == HUMAN:
        s.solved = await asyncio.to_thread(spot.build, s.table, s.decisions, spot.SAMPLES, s.memory, _scouting(s))
        if s.mode == "hint":
            _start_coach(s, "hint", s.solved, len(s.decisions))
    elif s.table.hand and s.table.hand.result:
        view = s.table.view()
        if s.log:
            s.log[-1].update(result=view["result"], names=[seat["name"] for seat in view["seats"]])
        _save(s)  # the hand is over
        _maybe_scout(s)
        _maybe_film(s)
        if s.challenge and len(s.table.history) >= CHALLENGE_HANDS:
            await asyncio.to_thread(_post_result, s.challenge, _result(s))


def _players(s: Session) -> str:
    return "; ".join(f"{seat['name']} (seat {seat['seat']}" + (f", {seat['style']}" if seat["style"] else "") + ")"
                     for seat in s.table.view()["seats"])


def _maybe_film(s: Session) -> None:
    """Every FILM_EVERY hands, have the coach review the stretch in the background and post it to the inbox."""
    first, last = s.filmed + 1, len(s.table.history)
    if last - s.filmed < FILM_EVERY or os.environ.get("COACH") == "off" or (s.filming and not s.filming.done()):
        return
    s.filmed = last  # whatever happens, this stretch is not studied twice
    if sum(first <= d.hand <= last for d in s.decisions) < FILM_MIN_DECISIONS:
        return
    con = spot.session_database(s.table, s.decisions, s.memory, _scouting(s))  # a copy as of now: play goes on

    retry = s.film_retried

    async def run() -> None:
        s.film_hands = (first, last)
        try:
            result = await coach.film_study(con, first, last, _players(s), session_id=s.sid, visitor=s.player)
            s.turns.append(result.record())
            if not result.claims:
                return  # nothing verified: post nothing
            note = {"id": f"{s.sid}-{last}", "session_id": s.sid, "created": time.time(), "hands": [first, last],
                    **{k: v for k, v in _coach_json("film", result).items() if k in
                       ("kind", "headline", "claims", "queries", "blocked", "status", "model", "effort", "seconds", "note")}}
            await asyncio.to_thread(storage.open_store().put, f"players/{s.player}/inbox/{note['id']}.json", note)
            s.inbox += 1
        except Exception:
            log.exception("Film study failed for session %s", s.sid)
            if retry:  # tried twice: give up on this stretch, and let the next one have its own retry
                s.film_retried = False
            else:      # try this stretch once more at the next hand's end
                s.film_retried, s.filmed = True, first - 1
            return
        finally:
            s.film_hands = None
        s.film_retried = False

    s.film_hands = (first, last)  # set before the task starts, so the response that ends this hand already says so
    s.filming = asyncio.create_task(run())


def _inbox(player: str) -> list[dict]:
    store = storage.open_store()
    notes = [store.get(k) for k in store.keys(f"players/{player}/inbox/")]
    return sorted((n for n in notes if n), key=lambda n: -n["created"])


def _scouting(s: Session) -> list[dict]:
    """The opponents' move counts, with the Scout's read where there is one."""
    return [{**row, "read": s.reads.get(row["seat"], {}).get("style")} for row in scout.stats(s.table)]


def _maybe_scout(s: Session) -> None:
    """At a mystery table, every few hands, send the Scout to read each bot (in the background)."""
    hands = len(s.table.history)
    if not s.table.mystery or hands % scout.SCOUT_EVERY or os.environ.get("SCOUT", os.environ.get("COACH")) == "off":
        return
    if s.scouting and not s.scouting.done():
        return

    async def run() -> None:
        try:
            if caps.take(s.player):
                return  # over today's limit: keep the old assumption
            s.reads.update(await scout.scout_table(s.table))
            _save(s)  # the hand was saved before the reads arrived: save again so a restore has them
        except Exception:  # a failed read just leaves the old assumption in place
            log.exception("Scout failed for session %s", s.sid)

    s.scouting = asyncio.create_task(run())


# ---- challenges: the same 20 deals against the same bots, ranked by decisions ---------

CHALLENGE_HANDS = 20
_challenge_lock = threading.Lock()  # one server instance: results are added one at a time


def _result(s: Session) -> dict:
    """A finished challenge, scored on decisions and never on chips won."""
    best = sum(d.bb_lost <= spot.TIE_BB for d in s.decisions)
    return {"session": s.sid[:8], "nickname": s.nickname, "decisions": len(s.decisions), "best": best,
            "pct_best": round(100 * best / len(s.decisions), 1) if s.decisions else 0.0,
            "bb_lost": round(sum(d.bb_lost for d in s.decisions), 2), "finished_at": time.time()}


def _post_result(cid: str, result: dict) -> None:
    try:
        with _challenge_lock:
            store = storage.open_store()
            doc = store.get(f"challenges/{cid}.json")
            if doc:
                doc["results"] = [r for r in doc["results"] if r["session"] != result["session"]] + [result]
                store.put(f"challenges/{cid}.json", doc)
    except Exception:  # like a failed save, this must never break the game
        log.exception("Could not post a result to challenge %s", cid)


def _challenge(cid: str) -> dict:
    doc = storage.open_store().get(f"challenges/{cid}.json") if SESSION_ID.fullmatch(cid.ljust(16, "0")) else None
    if not doc:
        raise HTTPException(404, "No challenge found with that link.")
    return doc


def _challenge_json(doc: dict) -> dict:
    """What a visitor may know about a challenge. Never the seed: the deals can be worked out from it."""
    ranked = sorted(doc["results"], key=lambda r: (-r["pct_best"], r["bb_lost"], r["finished_at"]))
    return {"challenge_id": doc["id"], "hands": doc["hands"], "mystery": doc["mystery"],
            "bots": [None if doc["mystery"] else {"style": b, "name": name, "label": bots.STYLES[b].label}
                     for b, name in zip(doc["bots"], bot_names(doc["bots"]))],
            "results": [{"place": i, "nickname": r["nickname"] or f"Player {r['session'][:4]}", "session": r["session"],
                         "pct_best": r["pct_best"], "best": r["best"], "decisions": r["decisions"], "bb_lost": r["bb_lost"]}
                        for i, r in enumerate(ranked, 1)]}


def _state(sid: str, s: Session, **extra) -> dict:
    if s.challenge:
        extra = {"challenge": {"id": s.challenge, "hands": CHALLENGE_HANDS, "played": sum(1 for h in s.table.history if h.result),
                               "session": sid[:8]}, **extra}
    return {"session_id": sid, "player_id": s.player, "mode": s.mode, "view": _view(s.table),
            "reads": [{"seat": seat, "style": bots.STYLES[r["style"]].label, "reason": r["reason"]}
                      for seat, r in sorted(s.reads.items())],
            # `n` numbers the player's decisions; the coach's hint and review of a move carry its number
            "n": len(s.decisions), "best": _best(s), "price_pct": _price(s),
            "coach_pending": [kind for kind, n in (("hint", len(s.decisions)), ("review", len(s.decisions) - 1))
                              if f"{kind}:{n}" in s.tasks and (kind == "review" or s.table.actor == HUMAN)],
            "inbox": s.inbox, "new_badges": _new_badges(s),
            "filming": list(s.film_hands) if s.film_hands else None,
            "hands_played": len(s.table.history), **extra}


def _new_badges(s: Session) -> list[dict]:
    """Badges earned since the page was last told, each told once."""
    new = _earned(s) - s.badges
    s.badges |= new
    return [{"key": b.key, "name": b.name, "goal": b.goal} for b in badges.BADGES if b.key in new]


def _moves(solved: spot.Spot) -> list[dict]:
    """Every legal move with its number from the actions table, for the bar chart beside the coach."""
    return [{"label": spot.describe(a), "move": a["move"], "size": a["size"], "ev_bb": a["ev_bb"],
             "recommended": a["recommended"], "chosen": bool(a["hero_chose"])}
            for a in sorted(solved.actions, key=lambda a: a["rank"])]


def _price(s: Session) -> float | None:
    """Review mode: the coach's price of a call (pot_odds_pct), shown before the move as "need X% to call", so the
    page and the coach's review quote the same number. Only the price: never the best move. (Hint mode's meter has it.)"""
    if s.mode != "review" or not s.solved or s.table.actor != HUMAN or not s.solved.info.to_call:
        return None
    return s.solved.con.cursor().execute("SELECT pot_odds_pct FROM spot").fetchone()[0]


def _best(s: Session) -> dict | None:
    """In Hint mode the best move is shown at once: code has it long before the coach explains it."""
    if s.mode != "hint" or not s.solved or s.table.actor != HUMAN:
        return None
    best = s.solved.best
    # the price meter comes from the call's own play-out, so it always agrees with the sign of its ev
    call = next((a for a in s.solved.actions if a["move"] == "call"), None)
    return {"hand": s.solved.info.hand, "move": best["move"], "raise_to_bb": best["raise_to_bb"],
            "meter": call and call["_meter"],
            "label": spot.describe(best), "moves": _moves(s.solved), "route": coach.pick_route(s.solved).kind,
            "headline": coach.headline(s.solved, "hint"), "note": coach.memory_note(s.solved, "hint")}


def _coach_json(kind: str, c: coach.Coaching) -> dict:
    return {
        "kind": kind, "hand": c.info.get("hand"), "street": c.info.get("street"),
        "status": c.status, "move": c.move, "raise_to_bb": c.raise_to_bb,
        "headline": c.headline, "note": c.note, "claims": [{**claim.model_dump(), "text": coach.display_text(claim.text)} for claim in c.claims],
        "queries": [{"id": q.id, "sql": q.sql, "rows": len(q.rows), "refused": q.refused, "error": q.error}
                    for q in c.queries],
        "blocked": [[{"reason": p.reason, "detail": p.detail} for p in answer] for answer in c.blocked],
        "model": c.info["model"], "effort": c.info["effort"], "route": c.info["route"], "quick": c.info.get("quick", False),
        "seconds": c.info["seconds"],
        "notice": c.error if c.error in caps.REASONS else None,  # today's coach limit was reached
    }


# ---- routes ----------------------------------------------------------------------------

@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/styles")
def styles():
    return [{"key": s.key, "label": s.label, "blurb": s.blurb, "name": BOT_NAMES[s.key]} for s in bots.STYLES.values()]


@app.post("/api/table")
async def new_table(req: NewTable):
    try:
        if req.challenge:  # the challenge decides the bots and the deals; the coach reviews after each move
            doc = await asyncio.to_thread(_challenge, req.challenge)
            table, req.mode = Table(doc["bots"], mystery=doc["mystery"], deal_seed=doc["seed"]), "review"
        else:
            table = Table(req.bots, mystery=req.mystery, session_seed=secrets.randbits(32))  # saved with the session
    except ValueError as e:
        raise HTTPException(400, str(e))
    sid, player = secrets.token_urlsafe(16), req.player_id or secrets.token_urlsafe(16)
    earlier = await asyncio.to_thread(_earlier, player, sid)
    notes = await asyncio.to_thread(_inbox, player)
    s = _sessions[sid] = Session(table, req.mode, sid=sid, player=player, memory=_memory(earlier), earlier=earlier,
                                 inbox=len(notes), challenge=req.challenge,
                                 nickname=re.sub(r"[^\w .'-]", "", req.nickname or "").strip()[:20])
    s.badges = _earned(s)
    return _state(sid, _sessions[sid])


@app.post("/api/challenge")
async def new_challenge(req: NewChallenge):
    """A link a friend can open: the same bots and the same 20 deals for everyone who plays it."""
    if req.session:
        table = _session(req.session).table
        req.bots, req.mystery = [seat.style for seat in table.seats[1:]], table.mystery
    try:
        Table(req.bots, mystery=req.mystery)  # the same checks a table makes
    except ValueError as e:
        raise HTTPException(400, str(e))
    doc = {"id": secrets.token_urlsafe(9), "seed": secrets.randbits(32), "bots": req.bots, "mystery": req.mystery,
           "hands": CHALLENGE_HANDS, "created_at": time.time(), "results": []}
    await asyncio.to_thread(storage.open_store().put, f"challenges/{doc['id']}.json", doc)
    return _challenge_json(doc)


@app.get("/api/challenge/{cid}")
async def get_challenge(cid: str):
    return _challenge_json(await asyncio.to_thread(_challenge, cid))


@app.get("/api/table/{sid}")
async def get_table(sid: str):
    s = _session(sid)
    # everything a reloaded page needs; sessions saved by older versions have no hand log
    return _state(sid, s, log=s.log, explained=s.explained, log_missing=s.log_missing, log_since=LOG_SINCE)


@app.post("/api/table/{sid}/deal")
async def deal(sid: str):
    s = _session(sid)
    async with s.lock:
        if s.challenge and sum(1 for h in s.table.history if h.result) >= CHALLENGE_HANDS:
            raise HTTPException(409, f"This challenge is {CHALLENGE_HANDS} hands, and you have played them all.")
        try:
            s.table.start_hand()
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        start = _view(s.table)
        s.log.append({"hand": start["hand"], "position": start["seats"][HUMAN]["position"],
                      "cards": start["seats"][HUMAN]["cards"], "steps": [], "button": start["button"], "start": _chips(start),
                      "seats": [{"name": x["name"], "style": x["style"], "position": x["position"]} for x in start["seats"]]})
        steps = _play_bots(s.table)
        _log_steps(s, steps)
        await _open_turn(s)
        return _state(sid, s, start=start, steps=steps)


@app.post("/api/table/{sid}/act")
async def act(sid: str, move: Move):
    s = _session(sid)
    async with s.lock:
        if s.table.actor != HUMAN:
            raise HTTPException(409, "It isn't your turn.")
        solved = s.solved or await asyncio.to_thread(
            spot.build, s.table, s.decisions, spot.SAMPLES, s.memory, _scouting(s))
        try:
            event = s.table.act(HUMAN, move.action, move.amount)
        except ValueError as e:
            raise HTTPException(400, str(e))
        graded = solved.grade(move.action, move.amount)  # code grades every move, in either mode
        n = len(s.decisions)
        s.decisions.append(graded)
        _drop_earlier(s, n)
        if s.mode == "review":
            _start_coach(s, "review", solved, n)
        steps = [{"event": event, "view": _view(s.table)}, *_play_bots(s.table)]
        if s.log:  # (a session restored from before the log was kept has none)
            _log_steps(s, steps, n)
            s.log[-1]["steps"][-len(steps)].update(graded=asdict(graded), moves=_moves(solved))
        await _open_turn(s)
        return _state(sid, s, steps=steps, graded=asdict(graded), moves=_moves(solved))


@app.post("/api/table/{sid}/mode")
async def set_mode(sid: str, body: Mode):
    s = _session(sid)
    if s.challenge and body.mode != "review":
        raise HTTPException(409, "A challenge is played in Review mode, so nobody gets the answer first.")
    async with s.lock:
        s.mode = body.mode
        n = len(s.decisions)
        if (s.mode == "hint" and s.solved and s.table.actor == HUMAN
                and f"hint:{n}" not in s.tasks and f"hint:{n}" not in s.explained):
            _start_coach(s, "hint", s.solved, n)
        if s.mode == "review":
            _stop_coach(s, "hint", n)
        return _state(sid, s)


@app.get("/api/table/{sid}/coach/{kind}")
async def get_coach(sid: str, kind: str, n: int | None = None):
    """Wait for the coach run about decision `n` (default: the current one) and return what it said."""
    s = _session(sid)
    if n is None:
        n = len(s.decisions) - (kind == "review")
    key = f"{kind}:{n}"
    if key in s.explained:
        return s.explained[key]
    task = s.tasks.get(key)
    if task is None:
        raise HTTPException(404, "The coach has nothing to say right now.")
    try:
        result = await asyncio.wait_for(asyncio.shield(task), COACH_WAIT_SECONDS)
    except asyncio.TimeoutError:
        raise HTTPException(504, "The coach is taking too long. Try again in a moment.")
    except coach.CoachDropped:  # dropped while the page was waiting for it: the player moved on
        return s.explained.get(key) or _moved_on(kind)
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
        con = solved.con if solved else await asyncio.to_thread(
            spot.session_database, s.table, s.decisions, s.memory, _scouting(s))
        result = await coach.answer_question(con, body.question, _players(s), solved, session_id=s.sid, visitor=s.player)
        s.turns.append(result.record())
        return _coach_json("ask", result)
    finally:
        s.asking = False


@app.get("/api/table/{sid}/stats")
async def stats(sid: str):
    """Numbers for the stats page. Every one is a query on the tables the coach reads."""
    s = _session(sid)
    con = await asyncio.to_thread(spot.session_database, s.table, s.decisions, s.memory, _scouting(s))

    def rows(sql: str) -> list[dict]:
        cur = con.execute(sql)
        return [dict(zip([d[0] for d in cur.description], r)) for r in cur.fetchall()]

    hands = [{"hand": h.number, "result_bb": spot.bb(h.result["payoffs"][HUMAN])}
             for h in s.table.history if h.result]
    totals = rows(f"""SELECT count(*) AS decisions, count(*) FILTER (WHERE bb_lost <= {leaks.MIN_BB}) AS best_moves,
                      coalesce(round(sum(bb_lost), 2), 0) AS bb_lost FROM history""")[0]
    return {
        "hands": len(hands), "result_bb": round(sum(h["result_bb"] for h in hands), 2), **totals,
        "by_hand": hands,
        "lost_by_hand": rows("SELECT hand, round(sum(bb_lost), 2) AS bb_lost FROM history GROUP BY hand ORDER BY hand"),
        "by_street": rows("""SELECT street, count(*) AS decisions, round(sum(bb_lost), 2) AS bb_lost FROM history
                             GROUP BY street ORDER BY list_position(['preflop', 'flop', 'turn', 'river'], street)"""),
        "leaks": leaks.summarize(rows("SELECT * FROM history")),
        "earlier": s.memory,
    }


@app.get("/api/table/{sid}/badges")
async def badge_board(sid: str):
    """Every badge, earned or not, with progress. Code only."""
    s = _session(sid)
    return badges.board(s.earlier, _measures(s), len(s.decisions))


@app.get("/api/table/{sid}/progress")
async def progress(sid: str):
    """The player's sessions in this browser, oldest first, ending with this one. Code only, no model."""
    s = _session(sid)
    before = [r for r in s.earlier if r.get("decisions")]
    now = [r for r in [_summary(s, time.time())] if r["decisions"]]
    return {"sessions": [_progress_row(r, False) for r in before] + [_progress_row(r, True) for r in now],
            "habits": _habit_trend(before, now)}


def _progress_row(r: dict, this: bool) -> dict:
    """One session. Summaries saved before December 3 have no best-move count, result or BB lost: those are None."""
    n = r["decisions"]
    return {"session": r["session_id"][:8], "saved_at": r["saved_at"], "this": this, "hands": r["hands"], "decisions": n,
            "best_pct": round(100 * r["best_moves"] / n, 1) if "best_moves" in r else None,
            "bb_lost_per_decision": round(r["bb_lost"] / n, 2) if "bb_lost" in r else None,
            "result_bb": r.get("result_bb")}


def _habit_trend(before: list[dict], now: list[dict], top: int = 3) -> list[dict]:
    """The costliest habits over every session, and how often each happened per 100 decisions, before and now."""
    def rate(rows: list[dict], leak: str, street: str) -> float | None:
        n = sum(r["decisions"] for r in rows)
        times = sum(x["decisions"] for r in rows for x in r["leaks"] if (x["leak"], x["street"]) == (leak, street))
        return round(100 * times / n, 1) if n else None
    merged = leaks.merge([r["leaks"] for r in before + now])[:top]
    return [{"leak": m["leak"], "street": m["street"], "before": rate(before, m["leak"], m["street"]),
             "now": rate(now, m["leak"], m["street"])} for m in merged]


@app.get("/api/table/{sid}/inbox")
async def inbox(sid: str):
    """The player's film studies, newest first, from this session and earlier ones."""
    s = _session(sid)
    notes = await asyncio.to_thread(_inbox, s.player)
    s.inbox = len(notes)
    return notes


@app.get("/api/table/{sid}/turns")
async def turns(sid: str):
    """One record per coach run: which model, how long, and what the flow guard blocked."""
    return _session(sid).turns
