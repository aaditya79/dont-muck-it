"""The Scout: a second agent that works out how hidden-style bots play.

At a mystery table the player isn't told the bots' styles, and the solver has to assume
something ("balanced") to model their ranges. The Scout improves on that. Code counts each
bot's public moves (how often it plays a hand, raises, bets, folds to a bet). One Scout run
per bot, all in parallel, reads those counts and names the closest of the five styles.

What the Scout can and can't do:
- It sees only the counts in `stats()`, which come from public moves. Never cards.
- Its answer must be one of the five style names (the output type allows nothing else).
- Its reason may only use numbers that are in the counts it was given; otherwise the
  reason is dropped and the read is kept.
- A read changes which style the solver assumes for that seat. It is a judgment, shown
  to the player as "the Scout's read", not as a fact.
"""

import asyncio
import json
from typing import Callable, Literal

from agents import Agent, Runner
from agents.models.interface import Model
from pydantic import BaseModel, Field

import coach
import flow_guard
import tracing
from poker import bots
from poker.engine import HUMAN, Table

MIN_HANDS = 8        # no read before a bot has been seen this many hands
SCOUT_EVERY = 8      # the app asks for new reads every this many hands
STYLE = Literal["tight", "loose", "bluffer", "station", "balanced"]


class Read(BaseModel):
    style: STYLE = Field(description="The closest of the five styles.")
    reason: str = Field(description="One short sentence that uses numbers from the counts, as digits.")


def stats(table: Table) -> list[dict]:
    """Per bot: what its public moves so far add up to. Percentages, one decimal."""
    rows = []
    for seat, who in enumerate(table.seats):
        if seat == HUMAN:
            continue
        hands = played = raised = checked_to = bets = faced = folds = 0
        for h in table.history:
            if not h.result or seat not in h.positions:
                continue  # unfinished, or restored from storage without its moves
            hands += 1
            mine = [(sit, kind) for s, sit, kind in h.decisions if s == seat]
            preflop = [(sit, kind) for sit, kind in mine if sit.street == 0]
            played += any(kind == "raise" or (kind == "call" and sit.to_call > 0) for sit, kind in preflop)
            raised += any(kind == "raise" for _, kind in preflop)
            for sit, kind in mine:
                if sit.street == 0:
                    continue
                if sit.to_call == 0:
                    checked_to, bets = checked_to + 1, bets + (kind == "raise")
                else:
                    faced, folds = faced + 1, folds + (kind == "fold")
        pct = lambda part, whole: round(100 * part / whole, 1) if whole else None  # noqa: E731
        rows.append({"seat": seat, "opponent": who.name, "hands": hands,
                     "played_pct": pct(played, hands), "raised_pct": pct(raised, hands),
                     "bet_pct": pct(bets, checked_to), "folded_to_bet_pct": pct(folds, faced)})
    return rows


INSTRUCTIONS = f"""You are a poker scout. You are given counts of one opponent's public moves at a
No-Limit Hold'em table. Say which of these five styles fits best:
{chr(10).join(f"- {s.key}: {s.blurb}" for s in bots.STYLES.values())}

What the counts mean:
- played_pct: share of hands where they put chips in before the flop by choice
- raised_pct: share of hands where they raised before the flop
- bet_pct: after the flop, how often they bet when checked to
- folded_to_bet_pct: after the flop, how often they folded when facing a bet
A count is null when it hasn't come up yet.

Answer with the style and one short reason. In the reason use only numbers from the counts, written
as digits with a % sign. You don't see anyone's cards and must not guess them."""


async def scout_one(row: dict, make_model: Callable[[str], Model]) -> dict | None:
    """One Scout run for one bot. None if it couldn't be read."""
    prompt = json.dumps(row)
    with tracing.turn("scout", None, None, coach.FAST_MODEL.split("/")[-1], None, prompt) as trace:
        for name in (coach.FAST_MODEL, coach.MODEL):  # the fast model first, the other one if it fails
            try:
                agent = Agent(name="Scout", model=make_model(name), instructions=INSTRUCTIONS, output_type=Read)
                async with coach._slots:
                    out: Read = (await Runner.run(agent, prompt, max_turns=2)).final_output
            except Exception:
                continue
            given = [v for v in row.values() if isinstance(v, (int, float))]
            sourced = not flow_guard.unsourced_numbers(out.reason, given)
            tracing.note("scout reason: " + ("kept" if sourced else "dropped"), warning=not sourced, reason=out.reason)
            trace.finish("pass" if sourced else "block", "passed", {"style": out.style})
            return {"seat": row["seat"], "style": out.style, "reason": out.reason if sourced else None, "model": name}
        trace.finish("none", "failed", {})
    return None


async def scout_table(table: Table, make_model: Callable[[str], Model] | None = None) -> dict[int, dict]:
    """Read every bot that has been seen enough, all at once. Returns seat -> read."""
    rows = [r for r in stats(table) if r["hands"] >= MIN_HANDS]
    reads = await asyncio.gather(*(scout_one(r, make_model or coach.litellm_model) for r in rows))
    return {r["seat"]: r for r in reads if r}
