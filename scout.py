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
from pathlib import Path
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
COUNTS = ("played_pct", "raised_pct", "bet_pct", "folded_to_bet_pct", "raised_bet_pct")
# What each style's counts come to over thousands of simulated hands, per number of bots at the
# table (heads-up everyone plays far more hands). Made by `evals/scout_eval.py profiles`.
PROFILES = json.loads((Path(__file__).parent / "scout_profiles.json").read_text())


class Read(BaseModel):
    style: STYLE = Field(description="The closest of the five styles.")
    reason: str = Field(description="One short sentence that uses numbers from the counts, as digits.")


def stats(table: Table) -> list[dict]:
    """Per bot: what its public moves so far add up to. Percentages, one decimal."""
    rows = []
    for seat, who in enumerate(table.seats):
        if seat == HUMAN:
            continue
        hands = played = raised = checked_to = bets = faced = folds = reraises = 0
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
                    faced, folds, reraises = faced + 1, folds + (kind == "fold"), reraises + (kind == "raise")
        pct = lambda part, whole: round(100 * part / whole, 1) if whole else None  # noqa: E731
        rows.append({"seat": seat, "opponent": who.name, "hands": hands,
                     "played_pct": pct(played, hands), "raised_pct": pct(raised, hands),
                     "bet_pct": pct(bets, checked_to), "folded_to_bet_pct": pct(folds, faced),
                     "raised_bet_pct": pct(reraises, faced)})
    return rows


def instructions(n_bots: int) -> str:
    """The Scout's task, with what each style's counts usually are at a table this size."""
    typical = PROFILES[str(n_bots)]
    table = "\n".join(f"- {style}: " + ", ".join(f"{c} {typical[style][c]:g}" for c in COUNTS) for style in bots.STYLES)
    return f"""You are a poker scout. You are given counts of one opponent's public moves at a
No-Limit Hold'em table. Say which of these five styles fits best:
{chr(10).join(f"- {s.key}: {s.blurb}" for s in bots.STYLES.values())}

What the counts mean:
- played_pct: share of hands where they put chips in before the flop by choice
- raised_pct: share of hands where they raised before the flop
- bet_pct: after the flop, how often they bet when checked to
- folded_to_bet_pct: after the flop, how often they folded when facing a bet
- raised_bet_pct: after the flop, how often they raised when facing a bet
A count is null when it hasn't come up yet.

What each style's counts usually are at a table with {n_bots} bot{"s" if n_bots != 1 else ""} (long-run averages):
{table}

How to decide: compare all five counts with each style's usual counts and pick the style that is
closest overall. No single count decides it. played_pct alone is misleading: with few players
everyone plays many hands. folded_to_bet_pct separates a station (rarely folds) from tight and
balanced (fold often); bet_pct and raised_bet_pct separate a bluffer. With few hands the
after-the-flop counts are noisy, so lean on the before-the-flop ones.

Answer with the style and one short reason. In the reason use only numbers from the opponent's own
counts, written as digits with a % sign. You don't see anyone's cards and must not guess them."""


def closest(row: dict, n_bots: int) -> str:
    """The style whose usual counts are nearest to this bot's. Plain code: the yardstick the Scout
    agent is measured against in evals/scout_eval.py."""
    def distance(style: str) -> float:
        usual, total, used = PROFILES[str(n_bots)][style], 0.0, 0
        for c in COUNTS:
            if row.get(c) is not None:
                total, used = total + (row[c] - usual[c]) ** 2, used + 1
        return total / used if used else 0.0
    return min(bots.STYLES, key=distance)


async def scout_one(row: dict, make_model: Callable[[str], Model], n_bots: int) -> dict | None:
    """One Scout run for one bot. None if it couldn't be read."""
    prompt = json.dumps(row)
    with tracing.turn("scout", None, None, coach.FAST_MODEL.split("/")[-1], None, prompt) as trace:
        for name in (coach.FAST_MODEL, coach.MODEL):  # the fast model first, the other one if it fails
            try:
                agent = Agent(name="Scout", model=make_model(name), instructions=instructions(n_bots), output_type=Read)
                async with coach.slot(coach.Ticket(coach.PRIORITY["scout"])):  # behind the moves in front of players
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
    n_bots = len(table.seats) - 1
    reads = await asyncio.gather(*(scout_one(r, make_model or coach.litellm_model, n_bots) for r in rows))
    return {r["seat"]: r for r in reads if r}
