"""The coach: an agent that explains the best move using only SQL results.

The coach can't do poker math. Its one tool runs SQL against the spot
tables, and every answer passes the flow guard before the player sees it:

    ask the model -> guard blocks? -> ask once more with the reasons
                  -> still blocked, or the model is down? -> template

The template is written by code from the same tables, so the player
always gets the right move even when the model misbehaves.

"Best move" here always means: best against these bots, assuming no more
betting after they respond. The coach is told to say so and the guard
blocks words that claim more.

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
from typing import Literal

from agents import (
    Agent, GuardrailFunctionOutput, ModelResponse, OutputGuardrailTripwireTriggered, RunContextWrapper,
    RunHooks, Runner, function_tool, output_guardrail, set_tracing_disabled,
)
from agents.models.interface import Model
from pydantic import BaseModel, Field

import flow_guard
from flow_guard import Ledger, Problem, Query
from poker.engine import STREETS
from poker.spot import TABLES, Spot, describe

MODEL = "vertex_ai/gemini-3.5-flash"
FALLBACK_MODEL = "vertex_ai/gemini-3.5-flash-lite"
MAX_TURNS = 8
BACKOFF_SECONDS = (1, 4)       # waits before retrying the main model, then the fallback gets one try
_slots = asyncio.Semaphore(3)  # Vertex returns 429 under parallel load
ASSUMPTION = "against these bots, assuming no more betting"  # what "best move" means here
log = logging.getLogger("coach")

set_tracing_disabled(True)     # the SDK's default exporter needs an OpenAI key; Langfuse comes later


class Advice(BaseModel):
    move: Literal["fold", "check", "call", "raise"] = Field(description="The best move.")
    raise_to_bb: float | None = Field(None, description="For a raise: the total bet in BB, from actions.raise_to_bb.")
    headline: str = Field(description="One short sentence the player reads first. Numbers as digits.")
    reasons: list[str] = Field(description="Two or three short reasons. Every number is written as digits "
                                           "and comes from a query result.")
    cited_rows: list[str] = Field(description="Row ids the reasons rely on, like 'q1.r2'.")

    def text(self) -> str:
        return " ".join([self.headline, *self.reasons])


@dataclass
class CoachContext:
    spot: Spot
    mode: str        # 'hint' before the player moves, 'review' after
    ledger: Ledger
    tokens: Counter = field(default_factory=Counter)  # requests, input, output: summed over the turn


@dataclass
class Coaching:
    advice: Advice
    status: str                   # 'passed', 'retried' (passed on the second try), or 'template'
    queries: list[Query]          # every query this turn, refused ones included
    blocked: list[list[Problem]] = field(default_factory=list)  # guard problems per blocked answer
    error: str | None = None      # why the model couldn't answer, if it couldn't
    info: dict = field(default_factory=dict)  # hand, street, mode, seconds, token counts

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
            "invented_numbers_caught": every.count("invented_number"),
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
        task = ("The player is about to act. Tell them the best move and why. "
                "Start by reading the actions table, best move first.")
    else:
        task = ("The player has just moved. The actions table marks their move with hero_chose and "
                "gives bb_lost. Say whether it was the best move, how many BB it lost, and why the "
                "best move is better. `move` in your answer is still the best move.")
    notes = []
    if len(info.opponents) > 1:
        notes.append("Several opponents are in. Use spot.equity_pct for the chance to beat them all.")
    if info.to_call:
        notes.append("There is a bet to call. Compare spot.pot_odds_pct with spot.equity_pct.")
    if any(o.label == "unknown" for o in info.opponents):
        notes.append("Opponent styles are unknown at this table, so don't describe how they play.")
    if info.street == 0:
        notes.append("It is preflop: there is no board yet.")
    return f"""You are a poker coach at a play-money No-Limit Hold'em table.
You cannot do poker math yourself. Every number you say must come from a SQL query you ran this turn.

{task}

Tables (money is in big blinds, BB):
{schema}

Rules:
- Use the run_sql tool. One SELECT per call.
- The best move is the row of actions with rank 1. Never recommend a different move.
- Copy numbers exactly as the results show them. Don't add, subtract, or estimate.
- Write every number as digits: "1", not "one"; "50%", not "half". Spelled-out numbers are rejected,
  so also avoid "one" as a pronoun ("this move", not "this one"). A size label from the tables,
  like "half pot", is fine.
- The numbers look one step ahead: opponents respond to this move, then there is no more betting.
  So say the move is best "{ASSUMPTION}". Never call it optimal, GTO, guaranteed, or always right.
- Write cards and hands the way the tables do (Ah, T9s). Give money in BB.
- The opponents' hole cards are hidden. Don't try to read them.
- Keep it short and plain. A beginner should understand it.
{chr(10).join("- " + n for n in notes)}"""


@output_guardrail
def flow_guardrail(ctx: RunContextWrapper[CoachContext], agent: Agent, advice: Advice) -> GuardrailFunctionOutput:
    c = ctx.context
    problems = flow_guard.check_advice(c.spot, c.ledger, advice.move, advice.raise_to_bb,
                                       advice.text(), advice.cited_rows)
    return GuardrailFunctionOutput(output_info=problems, tripwire_triggered=bool(problems))


class _CountTokens(RunHooks):
    async def on_llm_end(self, context: RunContextWrapper[CoachContext], agent: Agent, response: ModelResponse) -> None:
        context.context.tokens.update(model_requests=1, input_tokens=response.usage.input_tokens,
                                      output_tokens=response.usage.output_tokens)


def litellm_model(name: str) -> Model:
    from agents.extensions.models.litellm_model import LitellmModel  # slow import, only needed live
    os.environ.setdefault("VERTEXAI_PROJECT", "agent-hijack")
    os.environ.setdefault("VERTEXAI_LOCATION", "global")
    return LitellmModel(model=name)


def build_agent(model: Model) -> Agent[CoachContext]:
    return Agent(
        name="Coach", model=model, instructions=instructions, tools=[run_sql],
        output_type=Advice, output_guardrails=[flow_guardrail],
    )


# ---- one turn of coaching --------------------------------------------------------------

def template(spot: Spot, mode: str) -> Advice:
    """The answer code can always give, straight from the tables."""
    best, row = spot.best, spot.con.execute("SELECT equity_pct FROM spot").fetchone()
    reasons = [f"It gains {best['ev_bb']:g} BB compared with folding.",
               f"Your chance to win at showdown is {row[0]:g}%."]
    headline = f"Best move {ASSUMPTION}: {describe(best)}."
    chosen = next((a for a in spot.actions if a["hero_chose"]), None)
    if mode == "review" and chosen:
        if spot.is_best(chosen["move"], chosen["raise_to_bb"]):
            headline = f"Good move: {describe(chosen)} is the best play {ASSUMPTION}."
        else:
            headline = f"You chose {describe(chosen)}. The best move {ASSUMPTION}, was {describe(best)}."
            reasons.insert(0, f"Your move lost {chosen['bb_lost']:g} BB.")
    return Advice(move=best["move"], raise_to_bb=best["raise_to_bb"], headline=headline,
                  reasons=reasons, cited_rows=[])


async def _ask(models: list[Model], prompt: str, ctx: CoachContext) -> Advice:
    """Run the agent once. Model errors (429s, timeouts) back off, then move to the fallback model."""
    plan = [(models[0], wait) for wait in (0, *BACKOFF_SECONDS)] + [(m, 0) for m in models[1:]]
    last_error = None
    for model, wait in plan:
        await asyncio.sleep(wait)
        try:
            async with _slots:
                result = await Runner.run(build_agent(model), prompt, context=ctx, max_turns=MAX_TURNS,
                                          hooks=_CountTokens())
            return result.final_output
        except OutputGuardrailTripwireTriggered:
            raise
        except Exception as e:  # anything the provider or the SDK throws: try the next option
            last_error = e
    raise last_error


async def advise(spot: Spot, mode: str = "hint", models: list[Model] | None = None) -> Coaching:
    """Coach one spot. For 'review', call spot.choose() or spot.grade() first."""
    models = models or [litellm_model(MODEL), litellm_model(FALLBACK_MODEL)]
    ctx = CoachContext(spot, mode, Ledger(spot.con))
    prompt = "Give your hint for this spot." if mode == "hint" else "Review the move the player just made."
    started, blocked, error, advice = time.perf_counter(), [], None, None
    for attempt in (1, 2):
        try:
            advice = await _ask(models, prompt, ctx)
            break
        except OutputGuardrailTripwireTriggered as e:
            problems = e.guardrail_result.output.output_info
            blocked.append(problems)
            prompt += ("\n\nYour last answer was blocked for these reasons:\n"
                       + "\n".join(f"- {p.detail}" for p in problems)
                       + "\nRun the queries you need again and fix every one.")
        except Exception as e:
            error = f"{type(e).__name__}: {str(e).splitlines()[0][:300]}"
            break
    status = "template" if advice is None else "retried" if blocked else "passed"
    info = {"hand": spot.info.hand, "street": STREETS[spot.info.street], "mode": mode,
            "seconds": round(time.perf_counter() - started, 2), **ctx.tokens}
    result = Coaching(advice or template(spot, mode), status, ctx.ledger.queries, blocked, error, info)
    line = json.dumps(result.record())
    log.info(line)
    if os.environ.get("COACH_LOG"):  # also keep the lines in a file, one JSON object per turn
        with open(os.environ["COACH_LOG"], "a") as f:
            f.write(line + "\n")
    return result
