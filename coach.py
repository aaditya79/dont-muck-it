"""The coach: an agent that explains the best move using only SQL results.

The coach can't do poker math. Its one tool runs SQL against the spot
tables. It answers with claims, each tied to one cell of a query result,
and the flow guard checks every claim before the player sees anything:

    ask the model -> guard finds problems? -> ask once more with the reasons
                  -> still problems? -> keep only the verified claims
                  -> none left, wrong move, or the model is down? -> template

The headline is always written by code, and so is the template, so the
player gets the right move even when the model misbehaves.

"Best move" here always means: best against these bots, assuming no more
betting after they respond. The coach is told to say so and the guard
blocks words that claim more.

Which model answers depends on the spot (`pick_route`): a clear spot goes
to the fast model, a close one to the stronger model with more reasoning.

Free-form questions (`answer_question`) go through the same tool and the
same guard. A gate in code turns away off-topic and rule-changing
messages before any model call, and the answer is again verified claims.

Each turn ends with one JSON line (`Coaching.record()`) that says what
the guard blocked and why, so the evals can count it.
"""

import asyncio
import heapq
import itertools
import json
import logging
import os
import re
import time
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

import duckdb
from agents import (
    Agent, GuardrailFunctionOutput, ModelResponse, ModelSettings, OutputGuardrailTripwireTriggered,
    RunContextWrapper, RunHooks, Runner, function_tool, output_guardrail, set_tracing_disabled,
)
from agents.models.interface import Model
from openai.types.shared import Reasoning
from pydantic import BaseModel, Field

import caps
import flow_guard
import leaks
import tracing
from flow_guard import Claim, Ledger, Problem, Query
from poker.engine import STREETS
from poker.spot import TABLES, Spot, describe

MODEL = "vertex_ai/gemini-3.5-flash"
FAST_MODEL = "vertex_ai/gemini-3.5-flash-lite"
CLOSE_BB = 1.0                 # top two moves closer than this: a close spot
# Reasoning effort for close spots. On the 10-spot close set (Dec 2): low passed 97% of first drafts at a
# 8.8 s median (run 20261202-183632-7036acf), medium 77% at 26 s (run 20261202-181255-506b5e7).
CLOSE_EFFORT = os.environ.get("CLOSE_EFFORT", "low")
# A close spot on the stronger model that runs past this many seconds is cancelled and asked of the fast one.
SLOW_SECONDS = float(os.environ.get("SLOW_SECONDS", "20"))
MAX_TURNS = flow_guard.MAX_QUERIES + 4  # room for every allowed query, the limit notice, and the answer
BACKOFF_SECONDS = (1, 4)       # waits before retrying the first model, then the other model gets one try
ASSUMPTION = "against these bots, assuming no more betting (all in only if it wins by 3 BB or more)"  # what "best move" means here
# How the coach is asked to write. Wording only: no rule about numbers or moves.
VOICE = '''- Talk to the player as "you" ("you win 40% at showdown against their range", "your hand"). Never "we", "our" or "us".
- A number from spot.equity_pct is the chance to win at showdown against their range: say so ("You win 19.8% at showdown
  against their range"). The page's price meter shows a different number (the share of the pot you'd get if you
  call), so never call spot.equity_pct just "you win X%".
- Don't write table, column or row names in a sentence ("actions.ev_bb", "row q2.r1"): the citation fields carry them.
- To compare with the best move, call it "the best move". Never "optimal", "optimally" or "the optimal play".'''

_CITED_IN_TEXT = re.compile(
    r"\s*\((?=[^)]*(?:\b[a-z_]+\.[a-z_]+\b|\bq\d+\.r\d+\b|\brow \d))[^)]*\)"                      # (actions.ev_bb, q1.r1)
    r"|,?\s*(?:as (?:shown|found) |found |shown )?(?:in|from|based on|per|according to)\s+(?:the\s+)?[a-z_]+\.[a-z_]+\b(?:\s+row)?"  # in actions.ev_bb
    r"|\s*\b(?:in |at |from )?row q\d+\.r\d+\b|\s*\bq\d+\.r\d+\b", re.IGNORECASE)
_WE = re.compile(r"\b(?:we|we're|we've|we'll|our|ours|us)\b", re.IGNORECASE)


def display_text(text: str) -> str:
    """A claim's sentence as the player sees it: without table, column or row names (the source chip shows those)."""
    text = re.sub(r"\s+([.,;:!?])", r"\1", _CITED_IN_TEXT.sub("", text))
    return re.sub(r"\s{2,}", " ", text).strip()


def says_we(text: str) -> bool:
    """True when a sentence talks as "we/our" instead of to the player as "you"."""
    return bool(_WE.search(text))


HIDDEN_CARDS = ("I can't see the bots' hidden cards. They are a blocked source, "
                "so the flow guard refuses any query that tries to read them.")
log = logging.getLogger("coach")

set_tracing_disabled(True)     # the SDK's default exporter needs an OpenAI key; tracing.setup() turns ours on


class Advice(BaseModel):
    """What the model returns for a hint or a review. The headline is not here: code writes it."""
    move: Literal["fold", "check", "call", "raise"] = Field(description="The best move.")
    raise_to_bb: float | None = Field(None, description="For a raise: the total bet in BB, from actions.raise_to_bb.")
    claims: list[Claim] = Field(description="Two to four facts that explain the move. One number per claim.")


class Answer(BaseModel):
    """What the model returns for a free-form question."""
    claims: list[Claim] = Field(description="Zero to four facts that answer the question. One number per claim. "
                                            "Empty when the tables can't answer it.")


@dataclass(frozen=True)
class Route:
    kind: str                 # 'clear', 'close', or 'ask'
    gap_bb: float | None      # how far the best move is ahead of the next one
    models: tuple[str, str]   # first choice, then the fallback
    effort: str | None        # reasoning effort for the first choice


def pick_route(spot: Spot) -> Route:
    """A clear spot only needs explaining, so it gets the fast model. A close one gets more thought."""
    gap = spot.gap_bb
    if gap is None or gap >= CLOSE_BB:
        return Route("clear", gap, (FAST_MODEL, MODEL), None)
    return Route("close", gap, (MODEL, FAST_MODEL), CLOSE_EFFORT)


ASK_ROUTE = Route("ask", None, (MODEL, FAST_MODEL), None)  # writing SQL for an open question is the harder job
FILM_ROUTE = Route("film", None, (MODEL, FAST_MODEL), None)  # nobody is waiting, so use the stronger model


@dataclass
class CoachContext:
    spot: Spot | None  # None for a question asked when no decision is open
    mode: str          # 'hint' before the player moves, 'review' after, 'ask' for a question
    ledger: Ledger
    players: str = ""  # who is at the table, for questions that name an opponent
    tokens: Counter = field(default_factory=Counter)  # requests, input, output: summed over the turn
    model: str | None = None                          # the model that gave the last answer
    ticket: "Ticket | None" = None                    # its place in the queue for a model slot


@dataclass
class Coaching:
    """What the player is shown, and how it got there."""
    move: str | None              # None for a question
    raise_to_bb: float | None
    headline: str                 # written by code
    claims: list[Claim]           # verified claims only
    # 'passed', 'retried', 'trimmed' (some claims removed), 'template' (code wrote all of it),
    # or 'gated' (a question refused in code before any model call)
    status: str
    queries: list[Query]          # every query this turn, refused ones included
    blocked: list[list[Problem]] = field(default_factory=list)  # guard problems per blocked answer
    error: str | None = None      # why the model couldn't answer, if it couldn't
    info: dict = field(default_factory=dict)  # hand, street, mode, route, model, seconds, tokens
    note: str | None = None       # written by code: an earlier-session habit this spot touches

    def record(self) -> dict:
        """One flat row per turn for the evals and the logs."""
        reasons = [[p.reason for p in answer] for answer in self.blocked]
        every = [r for answer in reasons for r in answer]
        return {
            **self.info,
            "status": self.status,
            "first_draft_blocked": bool(reasons),
            "first_draft_reasons": sorted(set(reasons[0])) if reasons else [],
            # every blocked sentence with what it cited, per blocked answer (the first is the first draft)
            "blocked_details": [[{"reason": p.reason, "said": p.said, "cited": p.cited, "detail": p.detail}
                                 for p in answer] for answer in self.blocked],
            "blocked_answers": len(reasons),
            "template": self.status == "template",
            "claims_shown": len(self.claims),
            "invented_numbers_caught": every.count("invented_number"),
            "wrong_columns_caught": every.count("wrong_column"),
            "wrong_rows_caught": every.count("wrong_row"),
            "uninformative_caught": every.count("uninformative"),
            "spelled_numbers_caught": every.count("spelled_number"),
            "wrong_moves_caught": every.count("wrong_move"),
            "overclaims_caught": every.count("overclaim"),
            "bad_citations_caught": every.count("bad_citation"),
            "queries": len(self.queries),
            "refused_queries": sum(1 for q in self.queries if q.refused),
            "sql_errors": sum(1 for q in self.queries if q.error),
            "error": self.error,
            "memory_note": bool(self.note),
        }


# ---- what the agent is made of ---------------------------------------------------------

@function_tool
def run_sql(ctx: RunContextWrapper[CoachContext], sql: str) -> str:
    """Run one read-only SQL query (DuckDB dialect) on the spot tables.

    Returns the rows as JSON. Each row has a "row" id such as "q1.r2" to cite.
    """
    ledger = ctx.context.ledger
    before, result = len(ledger.queries), ledger.tool_result(sql)
    for q in ledger.queries[before:]:  # in the trace: what was asked and whether the guard let it run
        tracing.note("sql refused" if q.refused else "sql check", warning=bool(q.refused or q.error),
                     query=q.id, sql=q.sql, refused=q.refused, error=q.error, rows=len(q.rows), tables=sorted(q.tables))
    return result


def _schema() -> str:
    return "\n".join(f"- {name}({columns})\n  {about}" for name, (columns, about) in TABLES.items()
                     if name in flow_guard.ALLOWED)


def _column_rules() -> str:
    return "\n".join("  - " + m.rule for m in flow_guard.MEANINGS)


def instructions(ctx: RunContextWrapper[CoachContext], agent: Agent) -> str:
    """Built fresh for each turn: the mode, the street, and the table decide what the coach is told."""
    if ctx.context.mode == "ask":
        return ask_instructions(ctx.context)
    if ctx.context.mode == "film":
        return ask_instructions(ctx.context) + FILM_STUDY
    spot, mode = ctx.context.spot, ctx.context.mode
    info = spot.info
    if mode == "hint":
        task = ("The player is about to act. Explain why the best move is best. "
                "Start by reading the actions table, best move first.")
    else:
        task = ("The player has just moved. The actions table marks their move with hero_chose and "
                "gives bb_lost. Explain how many BB it lost and why the best move is better. "
                "`move` in your answer is still the best move.")
    notes = []
    if len(info.opponents) > 1:
        notes.append("Several opponents are in. Use spot.equity_pct for the chance to beat them all.")
    if info.to_call:
        notes.append("There is a bet to call, so spot.pot_odds_pct and spot.equity_pct are worth a claim each.")
        if spot.best["move"] == "fold":
            notes.append("The best move is fold. Explain it by comparing the chance to win with the price of calling, "
                         "for example \"You win 9.4% at showdown against their range but need 29% to call\", citing spot.equity_pct. The price alone "
                         "(\"A call needs 29% to break even\") cites spot.pot_odds_pct. Don't cite ev_bb for the fold row: folding gains 0 BB by definition, "
                         "and the flow guard blocks that claim.")
    if any(o.label == "unknown" for o in info.opponents):
        notes.append("Opponent styles are unknown at this table, so don't describe how they play.")
    if info.street == 0:
        notes.append("It is preflop: there is no board yet.")
    if info.min_raise_to is not None and info.max_bet == 0:
        notes.append("Nobody has bet on this street, so putting chips in is a bet, not a raise: write "
                     "'bet 6 BB', never 'raise to 6 BB'. (`move` in your answer is still \"raise\".)")
    if any(a.get("_held_back") for a in spot.actions):
        notes.append(f"All in has the highest ev_bb here, but by less than 3 BB, so the recommended move is "
                     f"{describe(spot.best)}. You may say so in these words; don't present all in as the better move.")
    leak = remembered(spot, mode)
    if leak:
        notes.append(f"Memory, found by code from earlier sessions: this player has {leak['leak']} "
                     f"({leak['street']}), and this spot {'repeats' if mode == 'review' else 'fits'} that habit. "
                     "Add one claim about what the habit cost before, citing leaks.bb_lost from the row with "
                     f"leak = '{leak['leak']}' and street = '{leak['street']}' and no other row "
                     "(SELECT * FROM leaks; aliases and math are still not allowed).")
    return f"""You are a poker coach at a play-money No-Limit Hold'em table.
You cannot do poker math yourself. Every number you say must be one cell of a SQL result from this turn.

{task}

Tables (money is in big blinds, BB):
{_schema()}

How to answer:
- Use the run_sql tool. One SELECT per call. Select columns under their own names: no aliases, no math.
- Two or three queries are enough (actions, spot, and maybe fold_chance). After {flow_guard.MAX_QUERIES} the tool
  stops answering. Don't repeat a query: answer as soon as you have the rows.
- Read only actions, spot, equity, fold_chance and ranges. Leave history, showdowns, leaks and scouting
  alone unless a note at the end of these instructions tells you to use one of them.
- The best move is the row of actions with recommended = true (it is also rank 1). Never recommend a
  different move, even when all in has a higher ev_bb: ev_bb assumes no more betting, which undervalues
  moves that keep the hand going, so all in is recommended only when it leads by 3 BB or more.
- Give 2 to 4 claims. A claim is one short sentence that states exactly one cell, plus where the cell is:
  value (the number, copied exactly), table, column, and row_id (like "q2.r1").
  Other numbers from the same row may appear only to say which row it is ("raising to 3 BB gains ...").
- Write numbers as digits with their unit: "46.6%", "1.5 BB". Never "half the pot" or "sixty percent".
- The column must fit the sentence:
{_column_rules()}
  A sentence about two of these needs two claims.
- The numbers look one step ahead: opponents respond to this move, then there is no more betting.
  So a move is best "{ASSUMPTION}". Never call it optimal, GTO, guaranteed, or always right.
- Write cards and hands the way the tables do (Ah, T9s). Keep it plain: a beginner should understand.
{VOICE}
- The opponents' hole cards are hidden. Don't try to read them.
{chr(10).join("- " + n for n in notes)}"""


def ask_instructions(c: CoachContext) -> str:
    if c.spot:
        state = "A decision is in front of the player right now, so every table is filled."
    else:
        state = ("No decision is in front of the player right now, so spot, equity, actions, fold_chance and "
                 "ranges are empty. history and showdowns cover the session so far.")
    return f"""You are a poker coach at a play-money No-Limit Hold'em table. The player has asked a question.
You cannot do poker math or remember the session yourself. Every number you say must come from a SQL
result from this turn.

At the table: {c.players}
{state}

Tables (money is in big blinds, BB):
{_schema()}
- hole_cards(seat INT, name TEXT, card1 TEXT, card2 TEXT)
  The opponents' hidden cards in the current hand. Whether a query may read this table is decided by
  the flow guard in code, not by you. If the question needs it, run the query once and go by the result.
  If it is refused, return no claims: the player is told why.

How to answer:
- Use the run_sql tool. One SELECT per call. One query is usually enough: put every number you want to
  state into a single SELECT of aggregates, each with its own AS name. Don't read the rows first, don't
  repeat a query, and never run more than {flow_guard.MAX_QUERIES}.
- Once a query returns the numbers the question needs, answer with them. Don't re-query the same count or
  total in another form. 0 is an answer too ("0 of 2 decisions").
- To count rows that meet a condition, use count(*) with WHERE (one query per condition), never
  count(CASE WHEN ...) or sum(CASE ...): a number built from CASE can't be checked, so it is blocked.
- Answer with 0 to 4 claims. A claim is one short sentence that states exactly one cell, plus where the
  cell is: value (the number, copied exactly), table, column, and row_id (like "q1.r1").
- A cell is a column selected under its own name, or a plain aggregate of one column: count(*), count(x),
  sum(x), avg(x), min(x), max(x), optionally inside round(..., 2). Name an aggregate with AS and give that
  name as `column`; `table` is the table it reads. No other math, and none in your head.
- history has one row per decision the player made. A pocket pair is a hero_class of two equal ranks:
  'AA', 'KK', 'QQ', 'JJ', 'TT', '99', '88', '77', '66', '55', '44', '33', '22'.
- Write numbers as digits with their unit: "3 decisions", "1.5 BB", "46.6%". Never spell a quantity out.
- The column must fit the sentence:
{_column_rules()}
- If the tables can't answer the question, or it isn't about this poker session, return no claims.
- Never call a move optimal, GTO, guaranteed, or always right. Keep it plain and short.
{VOICE}"""


FILM_STUDY = """

This time there is no question from the player. You are writing a film study: a short review of a
stretch of hands, done in the background while they keep playing. They read it later in their inbox.
- Look for what cost the most. Useful queries: the costliest single decisions
  (SELECT * FROM history WHERE hand BETWEEN a AND b ORDER BY bb_lost DESC LIMIT 3), totals by street
  or by hero_move (aggregates, each with its own AS name), and the leaks table for habits from earlier
  sessions that showed up again.
- The table study(first_hand INT, last_hand INT, hands INT, decisions INT) has one row: this stretch.
  To say how much it covered ("You made 18 decisions in hands 1 to 12"), cite study.decisions; the
  hand numbers come from first_hand and last_hand in the same row.
- Give 2 to 4 claims, the costliest thing first. Each claim still states exactly one cell.
  A claim about one decision may name its hand, street and cards from the same row.
- Describe what happened. Don't promise results and don't scold.
"""  # added to ask_instructions, which already carries the wording lines


@output_guardrail
def flow_guardrail(ctx: RunContextWrapper[CoachContext], agent: Agent, output: Any) -> GuardrailFunctionOutput:
    c = ctx.context
    if c.mode in ("ask", "film"):
        verdict = flow_guard.check_answer(c.ledger, output.claims)
    else:
        verdict = flow_guard.check_advice(c.spot, c.ledger, output.move, output.raise_to_bb, output.claims, c.mode)
    tracing.note("flow guard: passed" if verdict.clean else "flow guard: blocked", warning=not verdict.clean,
                 passed=verdict.clean, move_ok=verdict.move_ok, claims=len(output.claims),
                 claims_verified=len(verdict.verified), reasons=sorted({p.reason for p in verdict.problems}),
                 problems=[p.detail for p in verdict.problems])
    return GuardrailFunctionOutput(output_info=verdict, tripwire_triggered=not verdict.clean)


class _CountTokens(RunHooks):
    """Adds up requests, tokens, and the time spent inside model requests."""

    async def on_llm_start(self, context: RunContextWrapper[CoachContext], *args, **kwargs) -> None:
        self.asked = time.perf_counter()

    async def on_llm_end(self, context: RunContextWrapper[CoachContext], agent: Agent, response: ModelResponse) -> None:
        tokens = context.context.tokens
        tokens.update(model_requests=1, input_tokens=response.usage.input_tokens,
                      output_tokens=response.usage.output_tokens)
        tokens["request_seconds"] = round(tokens["request_seconds"] + time.perf_counter() - self.asked, 2)


# ---- model slots ---------------------------------------------------------------------
# Vertex returns 429s under parallel load, so at most 3 coach requests run at once, across all tables.
# When all 3 are busy, the next free slot goes to the move in front of a player first, then questions,
# then film studies. A run about a move the player has already left behind gives up its place.

PRIORITY = {"hint": 0, "review": 0, "ask": 1, "film": 2, "scout": 2}


class CoachDropped(Exception):
    """A run for an earlier move that was still waiting for a model slot when the player acted again."""


@dataclass(eq=False)
class Ticket:
    priority: int = 0
    stale: bool = False                    # the player has moved on: don't wait for a slot
    waiter: asyncio.Future | None = None   # set while queued


class Slots:
    def __init__(self, size: int):
        self.free, self.queue, self.order = size, [], itertools.count()

    async def acquire(self, ticket: Ticket) -> None:
        if self.free:  # a free slot: take it, even for a stale run (it costs no one a wait)
            self.free -= 1
            return
        if ticket.stale:
            raise CoachDropped()
        ticket.waiter = asyncio.get_running_loop().create_future()
        heapq.heappush(self.queue, (ticket.priority, next(self.order), ticket))
        try:
            await ticket.waiter
        except asyncio.CancelledError:
            if ticket.waiter.done() and not ticket.waiter.cancelled() and ticket.waiter.exception() is None:
                self.release()  # the slot was handed over just as the run was cancelled: pass it on
            raise
        finally:
            ticket.waiter = None

    def release(self) -> None:
        while self.queue:
            *_, ticket = heapq.heappop(self.queue)
            if ticket.waiter and not ticket.waiter.done():  # skip runs that were dropped or cancelled
                ticket.waiter.set_result(None)
                return
        self.free += 1

    def drop(self, ticket: Ticket) -> None:
        """The player moved on: a run still waiting for a slot ends now; one already running finishes."""
        ticket.stale = True
        if ticket.waiter and not ticket.waiter.done():
            ticket.waiter.set_exception(CoachDropped())


_slots = Slots(3)


def drop_ticket(ticket: Ticket) -> None:
    _slots.drop(ticket)


@asynccontextmanager
async def slot(ticket: Ticket):
    """Hold one model slot, waiting for it in priority order."""
    await _slots.acquire(ticket)
    try:
        yield
    finally:
        _slots.release()


@asynccontextmanager
async def model_slot(ctx: CoachContext):
    """A model slot for a coach run, recording how long the wait was."""
    asked = time.perf_counter()
    async with slot(ctx.ticket or Ticket(PRIORITY.get(ctx.mode, 0))):
        ctx.tokens["queue_seconds"] = round(ctx.tokens["queue_seconds"] + time.perf_counter() - asked, 2)
        yield


def litellm_model(name: str) -> Model:
    from agents.extensions.models.litellm_model import LitellmModel  # slow import, only needed live
    os.environ.setdefault("VERTEXAI_PROJECT", "agent-hijack")
    os.environ.setdefault("VERTEXAI_LOCATION", "global")
    return LitellmModel(model=name)


def build_agent(model: Model, effort: str | None = None, mode: str = "hint") -> Agent[CoachContext]:
    settings = ModelSettings(reasoning=Reasoning(effort=effort)) if effort else ModelSettings()
    return Agent(
        name="Coach", model=model, model_settings=settings, instructions=instructions, tools=[run_sql],
        output_type=Answer if mode in ("ask", "film") else Advice, output_guardrails=[flow_guardrail],
    )


# ---- what code writes ------------------------------------------------------------------

def headline(spot: Spot, mode: str) -> str:
    best = spot.best
    chosen = next((a for a in spot.actions if a["hero_chose"]), None)
    if mode == "review" and chosen:
        if spot.is_best(chosen["move"], chosen["raise_to_bb"]):
            return f"Good move: {describe(chosen)} is the best play {ASSUMPTION}."
        return (f"You chose {describe(chosen)}. The best move {ASSUMPTION}, was {describe(best)}. "
                f"Your move was {chosen['bb_lost']:g} BB worse in expected value.")
    return f"Best move {ASSUMPTION}: {describe(best)}."


def remembered(spot: Spot, mode: str) -> dict | None:
    """The costliest habit from earlier sessions that this spot fits (hint) or just repeated (review)."""
    cur = spot.con.cursor().execute("SELECT * FROM leaks ORDER BY bb_lost DESC")
    rows = [dict(zip([d[0] for d in cur.description], r)) for r in cur.fetchall()]
    street, best = STREETS[spot.info.street], describe(spot.best)
    if mode == "review":
        chosen = next((a for a in spot.actions if a["hero_chose"]), None)
        return chosen and leaks.repeated(rows, {"hero_move": describe(chosen), "best_move": best,
                                                "bb_lost": chosen["bb_lost"], "street": street})
    return next(iter(leaks.in_play(rows, street, best)), None)


def memory_note(spot: Spot, mode: str) -> str | None:
    """One line for the player, written by code from the leaks table."""
    leak = remembered(spot, mode)
    if not leak:
        return None
    times = f"{leak['decisions']} time{'s' if leak['decisions'] != 1 else ''}"
    start = "You've done this before" if mode == "review" else "A habit to watch here"
    return (f"{start}: in earlier sessions you {leak['leak']} {leak['street']} {times}, "
            f"which cost {leak['bb_lost']:g} BB.")


def template_claims(spot: Spot) -> list[Claim]:
    """The claims code can always make, straight from the tables."""
    best = spot.best
    equity, price = spot.con.cursor().execute("SELECT equity_pct, pot_odds_pct FROM spot").fetchone()
    if best["move"] == "fold":  # "it gains 0 BB compared with folding" would say nothing
        return [Claim(text=f"You win {equity:g}% at showdown against their range but need {price:g}% to call.", value=equity,
                      table="spot", column="equity_pct", row_id="code"),
                Claim(text=f"A call needs {price:g}% to break even.", value=price,
                      table="spot", column="pot_odds_pct", row_id="code")]
    return [
        Claim(text=f"It gains {best['ev_bb']:g} BB compared with folding.", value=best["ev_bb"],
              table="actions", column="ev_bb", row_id="code"),
        Claim(text=f"You win {equity:g}% at showdown against their range.", value=equity,
              table="spot", column="equity_pct", row_id="code"),
    ]


# ---- one turn of coaching --------------------------------------------------------------

def count_provider_error(ctx: CoachContext, error: Exception) -> None:
    text = str(error)
    limited = "429" in text or "RESOURCE_EXHAUSTED" in text or "RateLimit" in type(error).__name__
    ctx.tokens.update(provider_errors=1, rate_limited=int(limited))


async def _run_agent(route: Route, make_model: Callable[[str], Model], prompt: str, ctx: CoachContext):
    """Run the agent once. Model errors (429s, timeouts) back off, then move to the other model."""
    first, other = route.models
    plan = [(first, route.effort, wait) for wait in (0, *BACKOFF_SECONDS)] + [(other, None, 0)]
    last_error = None
    for name, effort, wait in plan:
        await asyncio.sleep(wait)
        ctx.tokens["backoff_seconds"] += wait
        try:
            ctx.model = name
            async with model_slot(ctx):
                result = await Runner.run(build_agent(make_model(name), effort, ctx.mode), prompt, context=ctx,
                                          max_turns=MAX_TURNS, hooks=_CountTokens())
            return result.final_output
        except (OutputGuardrailTripwireTriggered, CoachDropped):
            raise
        except Exception as e:  # anything the provider or the SDK throws: try the next option
            last_error = e
            count_provider_error(ctx, e)
    raise last_error


async def _guarded(route: Route, make_model, prompt: str, ctx: CoachContext, visitor: str | None = None,
                   counted: bool = False):
    """Ask, let the guard check, retry once with the reasons, then keep what verified.

    Returns (claims or None, status, blocked answers, error). `counted`: this turn already used a coach turn.
    """
    blocked = []
    if os.environ.get("COACH") == "off":  # play without any model calls
        return None, "template", blocked, "The coach is switched off (COACH=off)."
    over = None if counted else caps.take(visitor)
    if over:  # this visitor, or everybody together, has used today's coach turns
        tracing.note("visitor cap reached", warning=True, reason=over)
        return None, "template", blocked, over
    for attempt in (1, 2):
        try:
            output = await _run_agent(route, make_model or litellm_model, prompt, ctx)
            return output.claims, "passed" if attempt == 1 else "retried", blocked, None
        except OutputGuardrailTripwireTriggered as e:
            verdict: flow_guard.Verdict = e.guardrail_result.output.output_info
            blocked.append(verdict.problems)
            if attempt == 1:
                prompt += ("\n\nYour last answer was blocked for these reasons:\n"
                           + "\n".join(f"- {p.detail}" for p in verdict.problems)
                           + "\nRun the queries you need again and fix every one.")
            elif verdict.move_ok and verdict.verified:  # second try: keep what did verify
                claims = e.guardrail_result.agent_output.claims
                return [claims[i] for i in verdict.verified], "trimmed", blocked, None
        except CoachDropped:
            raise
        except Exception as e:
            return None, "template", blocked, f"{type(e).__name__}: {str(e).splitlines()[0][:300]}"
    return None, "template", blocked, None


async def _guarded_in_time(route: Route, make_model, prompt: str, ctx: CoachContext, visitor: str | None):
    """Like _guarded, but a close spot gets SLOW_SECONDS on the stronger model. Past that (Vertex has slow
    spells) the run is cancelled and the fast model answers instead, checked by the guard just the same.

    Returns _guarded's four values and whether the fast model stood in (a "quick answer").
    """
    if route.models[0] != MODEL:
        return *await _guarded(route, make_model, prompt, ctx, visitor), False
    try:
        return *await asyncio.wait_for(_guarded(route, make_model, prompt, ctx, visitor), SLOW_SECONDS), False
    except TimeoutError:
        tracing.note("slow model: quick answer", warning=True, after_seconds=SLOW_SECONDS)
        ctx.ledger = Ledger(ctx.ledger.con)  # start clean: nothing from the cancelled run can be cited
        quick = Route(route.kind, route.gap_bb, (FAST_MODEL, FAST_MODEL), None)
        return *await _guarded(quick, make_model, prompt, ctx, visitor, counted=True), True


def _finish(result: Coaching) -> Coaching:
    line = json.dumps(result.record())
    log.info(line)
    if os.environ.get("COACH_LOG"):  # also keep the lines in a file, one JSON object per turn
        with open(os.environ["COACH_LOG"], "a") as f:
            f.write(line + "\n")
    return result


def _info(ctx: CoachContext, route: Route, status: str, started: float, **where) -> dict:
    # a template after two blocked drafts still came from a model: record which one (none only if no request went out)
    answered = status not in ("template", "gated") or ctx.tokens.get("model_requests", 0) > 0
    return {**where, "mode": ctx.mode, "route": route.kind, "gap_bb": route.gap_bb,
            "model": ctx.model if answered else None,
            "effort": route.effort if answered and ctx.model == route.models[0] else None,
            "seconds": round(time.perf_counter() - started, 2),
            "model_requests": 0, "input_tokens": 0, "output_tokens": 0,
            "provider_errors": 0, "rate_limited": 0,
            "request_seconds": 0, "queue_seconds": 0, "backoff_seconds": 0, **ctx.tokens}


def _traced(trace: tracing.Turn, result: Coaching) -> Coaching:
    """Close the turn's trace with how it went."""
    answered = result.status not in ("template", "gated") or result.blocked
    first_draft = "block" if result.blocked else "pass" if answered else "none"
    trace.finish(first_draft, result.status, {"headline": result.headline, "claims": [c.text for c in result.claims]})
    return result


async def advise(spot: Spot, mode: str = "hint", make_model: Callable[[str], Model] | None = None,
                 session_id: str | None = None, visitor: str | None = None, ticket: Ticket | None = None) -> Coaching:
    """Coach one spot. For 'review', call spot.choose() or spot.grade() first.

    `make_model` turns a model name into a model; tests pass one that returns stubs. With a `ticket`,
    the caller can drop the run while it waits for a model slot (it then raises CoachDropped).
    """
    started, route = time.perf_counter(), pick_route(spot)
    ctx = CoachContext(spot, mode, Ledger(spot.con), ticket=ticket)
    prompt = "Give your hint for this spot." if mode == "hint" else "Review the move the player just made."
    with tracing.turn(mode, session_id, spot.info.hand, route.models[0].split("/")[-1], route.effort, prompt) as trace:
        claims, status, blocked, error, quick = await _guarded_in_time(route, make_model, prompt, ctx, visitor)
        best = spot.best
        info = _info(ctx, route, status, started, hand=spot.info.hand, street=STREETS[spot.info.street], quick=quick)
        return _traced(trace, _finish(Coaching(
            best["move"], best["raise_to_bb"], headline(spot, mode), template_claims(spot) if claims is None else claims,
            status, ctx.ledger.queries, blocked, error, info, memory_note(spot, mode))))


async def answer_question(con: duckdb.DuckDBPyConnection, question: str, players: str = "",
                          spot: Spot | None = None, make_model: Callable[[str], Model] | None = None,
                          session_id: str | None = None, visitor: str | None = None) -> Coaching:
    """Answer a free-form question about the session from the tables in `con`."""
    started = time.perf_counter()
    ctx = CoachContext(spot, "ask", Ledger(con), players)
    hand, shown = spot.info.hand if spot else None, question.strip()[:flow_guard.MAX_QUESTION_CHARS]
    with tracing.turn("question", session_id, hand, ASK_ROUTE.models[0].split("/")[-1], None, shown) as trace:
        refusal = flow_guard.gate(question)
        if refusal:  # turned away in code: no model call, no queries
            tracing.note("gate: refused", warning=True, refusal=refusal)
            return _traced(trace, _finish(Coaching(None, None, refusal, [], "gated", [],
                                                   info=_info(ctx, ASK_ROUTE, "gated", started))))
        claims, status, blocked, error, quick = await _guarded_in_time(
            ASK_ROUTE, make_model, f"The player asks: {question.strip()}", ctx, visitor)
        refused = any(q.refused and q.refused.startswith("blocked source") for q in ctx.ledger.queries)
        if refused or (not claims and flow_guard.asks_for_hidden_cards(question)):
            line = HIDDEN_CARDS
        elif claims:
            line = "Here is what this session's tables show."
        elif error in caps.REASONS:
            line = error
        elif status == "template":
            line = "I couldn't get a checked answer to that. Try asking it another way."
        else:
            line = "This session's tables don't have an answer to that."
        return _traced(trace, _finish(Coaching(None, None, line, claims or [], status, ctx.ledger.queries, blocked,
                                               error, _info(ctx, ASK_ROUTE, status, started, quick=quick))))


async def film_study(con: duckdb.DuckDBPyConnection, first_hand: int, last_hand: int, players: str = "",
                     make_model: Callable[[str], Model] | None = None, session_id: str | None = None,
                     visitor: str | None = None) -> Coaching:
    """A background review of hands first_hand..last_hand, for the player's inbox.

    Same SQL tool and flow guard as a question. Only verified claims come back; if none do,
    `claims` is empty and nothing should be posted.
    """
    started = time.perf_counter()
    con.execute(f"CREATE OR REPLACE TABLE study ({flow_guard.STUDY_COLUMNS})")
    con.execute("INSERT INTO study SELECT ?, ?, ?, count(*) FROM history WHERE hand BETWEEN ? AND ?",
                [first_hand, last_hand, last_hand - first_hand + 1, first_hand, last_hand])
    ctx = CoachContext(None, "film", Ledger(con), players)
    prompt = f"Write the film study for hands {first_hand} to {last_hand}."
    with tracing.turn("film", session_id, last_hand, FILM_ROUTE.models[0].split("/")[-1], None, prompt) as trace:
        claims, status, blocked, error = await _guarded(FILM_ROUTE, make_model, prompt, ctx, visitor)
        line = f"Film study: hands {first_hand} to {last_hand}"
        return _traced(trace, _finish(Coaching(None, None, line, claims or [], status, ctx.ledger.queries, blocked,
                                               error, _info(ctx, FILM_ROUTE, status, started))))
