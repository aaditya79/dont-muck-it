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

Each turn ends with one JSON line (`Coaching.record()`) that says what
the guard blocked and why, so the evals can count it.
"""

import asyncio
import json
import logging
import os
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Literal

from agents import (
    Agent, GuardrailFunctionOutput, ModelResponse, ModelSettings, OutputGuardrailTripwireTriggered,
    RunContextWrapper, RunHooks, Runner, function_tool, output_guardrail, set_tracing_disabled,
)
from agents.models.interface import Model
from openai.types.shared import Reasoning
from pydantic import BaseModel, Field

import flow_guard
from flow_guard import Claim, Ledger, Problem, Query
from poker.engine import STREETS
from poker.spot import TABLES, Spot, describe

MODEL = "vertex_ai/gemini-3.5-flash"
FAST_MODEL = "vertex_ai/gemini-3.5-flash-lite"
CLOSE_BB = 1.0                 # top two moves closer than this: a close spot
CLOSE_EFFORT = "high"          # reasoning effort for close spots
MAX_TURNS = 8
BACKOFF_SECONDS = (1, 4)       # waits before retrying the first model, then the other model gets one try
_slots = asyncio.Semaphore(3)  # Vertex returns 429 under parallel load
ASSUMPTION = "against these bots, assuming no more betting"  # what "best move" means here
log = logging.getLogger("coach")

set_tracing_disabled(True)     # the SDK's default exporter needs an OpenAI key; Langfuse comes later


class Advice(BaseModel):
    """What the model returns. The headline is not here: code writes it."""
    move: Literal["fold", "check", "call", "raise"] = Field(description="The best move.")
    raise_to_bb: float | None = Field(None, description="For a raise: the total bet in BB, from actions.raise_to_bb.")
    claims: list[Claim] = Field(description="Two to four facts that explain the move. One number per claim.")


@dataclass(frozen=True)
class Route:
    kind: str                 # 'clear' or 'close'
    gap_bb: float | None      # how far the best move is ahead of the next one
    models: tuple[str, str]   # first choice, then the fallback
    effort: str | None        # reasoning effort for the first choice


def pick_route(spot: Spot) -> Route:
    """A clear spot only needs explaining, so it gets the fast model. A close one gets more thought."""
    gap = spot.gap_bb
    if gap is None or gap >= CLOSE_BB:
        return Route("clear", gap, (FAST_MODEL, MODEL), None)
    return Route("close", gap, (MODEL, FAST_MODEL), CLOSE_EFFORT)


@dataclass
class CoachContext:
    spot: Spot
    mode: str        # 'hint' before the player moves, 'review' after
    ledger: Ledger
    tokens: Counter = field(default_factory=Counter)  # requests, input, output: summed over the turn
    model: str | None = None                          # the model that gave the last answer


@dataclass
class Coaching:
    """What the player is shown, and how it got there."""
    move: str
    raise_to_bb: float | None
    headline: str                 # written by code
    claims: list[Claim]           # verified claims only
    status: str                   # 'passed', 'retried', 'trimmed' (some claims removed), or 'template'
    queries: list[Query]          # every query this turn, refused ones included
    blocked: list[list[Problem]] = field(default_factory=list)  # guard problems per blocked answer
    error: str | None = None      # why the model couldn't answer, if it couldn't
    info: dict = field(default_factory=dict)  # hand, street, mode, route, model, seconds, tokens

    def record(self) -> dict:
        """One flat row per turn for the evals and the logs."""
        reasons = [[p.reason for p in answer] for answer in self.blocked]
        every = [r for answer in reasons for r in answer]
        return {
            **self.info,
            "status": self.status,
            "first_draft_blocked": bool(reasons),
            "first_draft_reasons": sorted(set(reasons[0])) if reasons else [],
            "blocked_answers": len(reasons),
            "template": self.status == "template",
            "claims_shown": len(self.claims),
            "invented_numbers_caught": every.count("invented_number"),
            "wrong_columns_caught": every.count("wrong_column"),
            "spelled_numbers_caught": every.count("spelled_number"),
            "wrong_moves_caught": every.count("wrong_move"),
            "overclaims_caught": every.count("overclaim"),
            "bad_citations_caught": every.count("bad_citation"),
            "queries": len(self.queries),
            "refused_queries": sum(1 for q in self.queries if q.refused),
            "sql_errors": sum(1 for q in self.queries if q.error),
            "error": self.error,
        }


# ---- what the agent is made of ---------------------------------------------------------

@function_tool
def run_sql(ctx: RunContextWrapper[CoachContext], sql: str) -> str:
    """Run one read-only SQL query (DuckDB dialect) on the spot tables.

    Returns the rows as JSON. Each row has a "row" id such as "q1.r2" to cite.
    """
    return ctx.context.ledger.run(sql).for_model()


def instructions(ctx: RunContextWrapper[CoachContext], agent: Agent) -> str:
    """Built fresh for each spot: the mode, the street, and the table decide what the coach is told."""
    spot, mode = ctx.context.spot, ctx.context.mode
    info = spot.info
    schema = "\n".join(
        f"- {name}({columns})\n  {about}" for name, (columns, about) in TABLES.items()
        if name in flow_guard.ALLOWED
    )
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
    if any(o.label == "unknown" for o in info.opponents):
        notes.append("Opponent styles are unknown at this table, so don't describe how they play.")
    if info.street == 0:
        notes.append("It is preflop: there is no board yet.")
    return f"""You are a poker coach at a play-money No-Limit Hold'em table.
You cannot do poker math yourself. Every number you say must be one cell of a SQL result from this turn.

{task}

Tables (money is in big blinds, BB):
{schema}

How to answer:
- Use the run_sql tool. One SELECT per call. Select columns under their own names: no aliases, no math.
- The best move is the row of actions with rank 1. Never recommend a different move.
- Give 2 to 4 claims. A claim is one short sentence that states exactly one cell, plus where the cell is:
  value (the number, copied exactly), table, column, and row_id (like "q2.r1").
  Other numbers from the same row may appear only to say which row it is ("raising to 3 BB gains ...").
- Write numbers as digits with their unit: "46.6%", "1.5 BB". Never "half the pot" or "sixty percent".
- The column must fit the sentence:
{chr(10).join("  - " + m.rule for m in flow_guard.MEANINGS)}
  A sentence about two of these needs two claims.
- The numbers look one step ahead: opponents respond to this move, then there is no more betting.
  So a move is best "{ASSUMPTION}". Never call it optimal, GTO, guaranteed, or always right.
- Write cards and hands the way the tables do (Ah, T9s). Keep it plain: a beginner should understand.
- The opponents' hole cards are hidden. Don't try to read them.
{chr(10).join("- " + n for n in notes)}"""


@output_guardrail
def flow_guardrail(ctx: RunContextWrapper[CoachContext], agent: Agent, advice: Advice) -> GuardrailFunctionOutput:
    c = ctx.context
    verdict = flow_guard.check_advice(c.spot, c.ledger, advice.move, advice.raise_to_bb, advice.claims)
    return GuardrailFunctionOutput(output_info=verdict, tripwire_triggered=not verdict.clean)


class _CountTokens(RunHooks):
    async def on_llm_end(self, context: RunContextWrapper[CoachContext], agent: Agent, response: ModelResponse) -> None:
        context.context.tokens.update(model_requests=1, input_tokens=response.usage.input_tokens,
                                      output_tokens=response.usage.output_tokens)


def litellm_model(name: str) -> Model:
    from agents.extensions.models.litellm_model import LitellmModel  # slow import, only needed live
    os.environ.setdefault("VERTEXAI_PROJECT", "agent-hijack")
    os.environ.setdefault("VERTEXAI_LOCATION", "global")
    return LitellmModel(model=name)


def build_agent(model: Model, effort: str | None = None) -> Agent[CoachContext]:
    settings = ModelSettings(reasoning=Reasoning(effort=effort)) if effort else ModelSettings()
    return Agent(
        name="Coach", model=model, model_settings=settings, instructions=instructions, tools=[run_sql],
        output_type=Advice, output_guardrails=[flow_guardrail],
    )


# ---- what code writes ------------------------------------------------------------------

def headline(spot: Spot, mode: str) -> str:
    best = spot.best
    chosen = next((a for a in spot.actions if a["hero_chose"]), None)
    if mode == "review" and chosen:
        if spot.is_best(chosen["move"], chosen["raise_to_bb"]):
            return f"Good move: {describe(chosen)} is the best play {ASSUMPTION}."
        return (f"You chose {describe(chosen)}. The best move {ASSUMPTION}, was {describe(best)}. "
                f"Your move lost {chosen['bb_lost']:g} BB.")
    return f"Best move {ASSUMPTION}: {describe(best)}."


def template_claims(spot: Spot) -> list[Claim]:
    """The claims code can always make, straight from the tables."""
    best = spot.best
    equity = spot.con.cursor().execute("SELECT equity_pct FROM spot").fetchone()[0]
    return [
        Claim(text=f"It gains {best['ev_bb']:g} BB compared with folding.", value=best["ev_bb"],
              table="actions", column="ev_bb", row_id="code"),
        Claim(text=f"Your chance to win at showdown is {equity:g}%.", value=equity,
              table="spot", column="equity_pct", row_id="code"),
    ]


# ---- one turn of coaching --------------------------------------------------------------

async def _ask(route: Route, make_model: Callable[[str], Model], prompt: str, ctx: CoachContext) -> Advice:
    """Run the agent once. Model errors (429s, timeouts) back off, then move to the other model."""
    first, other = route.models
    plan = [(first, route.effort, wait) for wait in (0, *BACKOFF_SECONDS)] + [(other, None, 0)]
    last_error = None
    for name, effort, wait in plan:
        await asyncio.sleep(wait)
        try:
            ctx.model = name
            async with _slots:
                result = await Runner.run(build_agent(make_model(name), effort), prompt, context=ctx,
                                          max_turns=MAX_TURNS, hooks=_CountTokens())
            return result.final_output
        except OutputGuardrailTripwireTriggered:
            raise
        except Exception as e:  # anything the provider or the SDK throws: try the next option
            last_error = e
    raise last_error


async def advise(spot: Spot, mode: str = "hint", make_model: Callable[[str], Model] | None = None) -> Coaching:
    """Coach one spot. For 'review', call spot.choose() or spot.grade() first.

    `make_model` turns a model name into a model; tests pass one that returns stubs.
    """
    route = pick_route(spot)
    ctx = CoachContext(spot, mode, Ledger(spot.con))
    prompt = "Give your hint for this spot." if mode == "hint" else "Review the move the player just made."
    started, blocked, error = time.perf_counter(), [], None
    best, claims, status = spot.best, [], "template"
    if os.environ.get("COACH") == "off":  # play without any model calls
        error = "The coach is switched off (COACH=off)."
    for attempt in (1, 2) if not error else ():
        try:
            advice = await _ask(route, make_model or litellm_model, prompt, ctx)
            claims, status = advice.claims, "passed" if attempt == 1 else "retried"
            break
        except OutputGuardrailTripwireTriggered as e:
            verdict: flow_guard.Verdict = e.guardrail_result.output.output_info
            blocked.append(verdict.problems)
            if attempt == 1:
                prompt += ("\n\nYour last answer was blocked for these reasons:\n"
                           + "\n".join(f"- {p.detail}" for p in verdict.problems)
                           + "\nRun the queries you need again and fix every one.")
            elif verdict.move_ok and verdict.verified:  # second try: keep what did verify
                advice = e.guardrail_result.agent_output
                claims, status = [advice.claims[i] for i in verdict.verified], "trimmed"
        except Exception as e:
            error = f"{type(e).__name__}: {str(e).splitlines()[0][:300]}"
            break
    if status == "template":
        claims = template_claims(spot)
    answered = status != "template"
    info = {"hand": spot.info.hand, "street": STREETS[spot.info.street], "mode": mode,
            "route": route.kind, "gap_bb": route.gap_bb,
            "model": ctx.model if answered else None,
            "effort": route.effort if answered and ctx.model == route.models[0] else None,
            "seconds": round(time.perf_counter() - started, 2),
            "model_requests": 0, "input_tokens": 0, "output_tokens": 0, **ctx.tokens}
    result = Coaching(best["move"], best["raise_to_bb"], headline(spot, mode), claims, status,
                      ctx.ledger.queries, blocked, error, info)
    line = json.dumps(result.record())
    log.info(line)
    if os.environ.get("COACH_LOG"):  # also keep the lines in a file, one JSON object per turn
        with open(os.environ["COACH_LOG"], "a") as f:
            f.write(line + "\n")
    return result
