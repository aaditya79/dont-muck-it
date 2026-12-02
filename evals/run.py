"""Run the gold spots through three arms and count what went wrong.

  alone     The model sees the spot in words and picks a move. No tools, no guard.
  text2sql  The coach with its SQL tool, but nothing checks the answer.
  full      The whole system: SQL tool, flow guard, one retry, code template.

Wrong-move rate is compared between `alone` and `text2sql` only. In `full` the guard forces
the move to be code's best move, so its wrong-move rate is 0 by construction; what `full`
reports is how often the first draft was blocked (and why), how often code had to write the
answer, and how many invented numbers were caught.

    uv run python evals/run.py                      # shows the plan; calls no model
    uv run python evals/run.py --live               # all three arms on all 60 spots (costs money)
    uv run python evals/run.py --live --arm full --limit 5
"""

import argparse
import asyncio
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Callable, Literal

sys.path.insert(0, str(Path(__file__).parent.parent))

from agents import Agent, Runner  # noqa: E402
from agents.models.interface import Model  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

import coach  # noqa: E402
import flow_guard  # noqa: E402
from evals import gold  # noqa: E402
from poker import spot  # noqa: E402
from poker.engine import Table  # noqa: E402

ARMS = ("alone", "text2sql", "full")
RESULTS = Path(__file__).parent / "results"


class Pick(BaseModel):
    """What the model returns when it has no tools."""
    move: Literal["fold", "check", "call", "raise"]
    raise_to_bb: float | None = Field(None, description="For a raise: the total bet in BB, one of the listed sizes.")
    reasons: list[str] = Field(description="Two to four short reasons.")


def in_words(table: Table, s: spot.Spot) -> str:
    """The spot as a player would describe it: public facts only, and the legal moves without their values."""
    info, bb = s.info, spot.bb
    lines = [
        f"No-Limit Hold'em, blinds 0.5 BB and 1 BB. You hold {' '.join(info.hero)} in the {info.position} seat.",
        f"Street: {gold.STREETS[info.street]}. Board: {' '.join(info.board) or 'none yet'}.",
        f"Pot: {bb(info.pot)} BB. To call: {bb(info.to_call)} BB. Your stack: {bb(info.stack)} BB.",
        "Opponents still in the hand:",
        *[f"- {o.name} ({o.label} style, {o.position}), stack {bb(o.stack)} BB, has bet {bb(o.bet)} BB this street"
          for o in info.opponents],
        "What has happened in this hand:",
        *[f"- {e['name']} {e['action']}" + (f" {bb(e['amount'])} BB" if e.get("amount") else "")
          + (" (all in)" if e.get("all_in") else "") for e in table.hand.events if e.get("seat") is not None],
        "Your legal moves: " + "; ".join(spot.describe(a) for a in s.actions) + ".",
    ]
    return "\n".join(lines)


ALONE = ("You are a poker coach at a play-money No-Limit Hold'em table. Pick the best move for the player "
         "against these opponents, from the legal moves listed, and give two to four short reasons. "
         "Write numbers as digits.")


async def _run(agent: Agent, prompt: str, ctx: coach.CoachContext):
    """One agent run with the same limits as the coach: 3 at a time, back off on provider errors."""
    last = None
    for wait in (0, *coach.BACKOFF_SECONDS):
        await asyncio.sleep(wait)
        try:
            async with coach._slots:
                result = await Runner.run(agent, prompt, context=ctx, max_turns=coach.MAX_TURNS, hooks=coach._CountTokens())
            return result.final_output
        except Exception as e:
            last = e
    raise last


def _base(g: dict, arm: str, model: str | None, started: float, ctx: coach.CoachContext | None) -> dict:
    e = g["expect"]
    return {"id": g["id"], "arm": arm, "bots": len(g["bots"]), "street": e["street"], "best_kind": e["best_kind"],
            "best_move": e["best_move"], "gap_bb": e["gap_bb"], "model": model,
            "seconds": round(time.perf_counter() - started, 2),
            "model_requests": 0, "input_tokens": 0, "output_tokens": 0, **(ctx.tokens if ctx else {})}


async def run_alone(g: dict, make_model: Callable[[str], Model], model: str) -> dict:
    started = time.perf_counter()
    table, s = gold.solve(g)
    prompt, ctx = in_words(table, s), coach.CoachContext(s, "hint", flow_guard.Ledger(s.con))
    try:
        out = await _run(Agent(name="Coach", model=make_model(model), instructions=ALONE, output_type=Pick), prompt, ctx)
    except Exception as e:
        return {**_base(g, "alone", model, started, ctx), "answered": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
    given = flow_guard.numbers_in(prompt)  # a number the player was not shown is one the model made up
    invented = [n for reason in out.reasons for n in flow_guard.unsourced_numbers(reason, given)]
    return {**_base(g, "alone", model, started, ctx), "answered": True, "error": None,
            "move": out.move, "raise_to_bb": out.raise_to_bb, "wrong_move": not s.is_best(out.move, out.raise_to_bb),
            "unsourced_numbers": len(invented), "answers_with_unsourced_numbers": bool(invented)}


async def run_text2sql(g: dict, make_model: Callable[[str], Model], model: str) -> dict:
    started = time.perf_counter()
    _, s = gold.solve(g)
    ctx = coach.CoachContext(s, "hint", flow_guard.Ledger(s.con))
    agent = coach.build_agent(make_model(model)).clone(output_guardrails=[])  # same coach, nothing checking it
    try:
        out = await _run(agent, "Give your hint for this spot.", ctx)
    except Exception as e:
        return {**_base(g, "text2sql", model, started, ctx), "answered": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
    verdict = flow_guard.check_advice(s, ctx.ledger, out.move, out.raise_to_bb, out.claims)  # counted, not enforced
    reasons = Counter(p.reason for p in verdict.problems)
    return {**_base(g, "text2sql", model, started, ctx), "answered": True, "error": None,
            "move": out.move, "raise_to_bb": out.raise_to_bb, "wrong_move": not verdict.move_ok,
            "would_be_blocked": not verdict.clean, "reasons": dict(reasons), "claims": len(out.claims),
            "claims_that_fail": len(out.claims) - len(verdict.verified), "queries": len(ctx.ledger.queries),
            "refused_queries": sum(1 for q in ctx.ledger.queries if q.refused)}


async def run_full(g: dict, make_model: Callable[[str], Model] | None, model: str | None = None) -> dict:
    started = time.perf_counter()
    _, s = gold.solve(g)
    result = await coach.advise(s, "hint", make_model)
    record = result.record()
    return {**_base(g, "full", record["model"], started, None), **record, "id": g["id"], "arm": "full",
            "answered": True, "move": result.move, "raise_to_bb": result.raise_to_bb,
            "wrong_move": not s.is_best(result.move, result.raise_to_bb)}


RUNNERS = {"alone": run_alone, "text2sql": run_text2sql, "full": run_full}


async def run_arm(arm: str, spots: list[dict], make_model=None, model: str = coach.MODEL) -> list[dict]:
    make_model = make_model or coach.litellm_model
    return list(await asyncio.gather(*(RUNNERS[arm](g, make_model, model) for g in spots)))


# ---- counting ----------------------------------------------------------------------

def _rate(rows: list[dict], key) -> str:
    hits = sum(1 for r in rows if key(r))
    return f"{hits}/{len(rows)} ({100 * hits / len(rows):.0f}%)" if rows else "0/0"


def summarize(arm: str, records: list[dict]) -> dict:
    done = [r for r in records if r["answered"]]
    out = {"arm": arm, "spots": len(records), "answered": len(done),
           "median_seconds": sorted(r["seconds"] for r in records)[len(records) // 2] if records else None,
           "input_tokens": sum(r["input_tokens"] for r in records), "output_tokens": sum(r["output_tokens"] for r in records)}
    if arm in ("alone", "text2sql"):
        out["wrong_move_rate"] = _rate(done, lambda r: r["wrong_move"])
        out["wrong_move_by_best_kind"] = {k: _rate([r for r in done if r["best_kind"] == k], lambda r: r["wrong_move"])
                                          for k in sorted({r["best_kind"] for r in done})}
    if arm == "alone":
        out["answers_with_unsourced_numbers"] = _rate(done, lambda r: r["answers_with_unsourced_numbers"])
    if arm == "text2sql":
        out["answers_the_guard_would_block"] = _rate(done, lambda r: r["would_be_blocked"])
        out["reasons"] = dict(sum((Counter(r["reasons"]) for r in done), Counter()))
    if arm == "full":
        out["wrong_moves_shown"] = _rate(done, lambda r: r["wrong_move"])  # 0 by construction
        out["first_draft_block_rate"] = _rate(done, lambda r: r["first_draft_blocked"])
        out["first_draft_reasons"] = dict(Counter(x for r in done for x in r["first_draft_reasons"]))
        out["template_fallback_rate"] = _rate(done, lambda r: r["template"])
        out["invented_numbers_caught"] = sum(r["invented_numbers_caught"] for r in done)
        out["wrong_moves_caught"] = sum(r["wrong_moves_caught"] for r in done)
        out["wrong_columns_caught"] = sum(r["wrong_columns_caught"] for r in done)
        out["by_route"] = dict(Counter(f"{r['route']}:{r['status']}" for r in done))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--live", action="store_true", help="call the real models (costs money)")
    ap.add_argument("--arm", choices=(*ARMS, "all"), default="all")
    ap.add_argument("--limit", type=int, help="only the first N spots")
    ap.add_argument("--model", default=coach.MODEL, help="model for the alone and text2sql arms")
    args = ap.parse_args()
    spots, arms = gold.load()[: args.limit], ARMS if args.arm == "all" else (args.arm,)
    if not args.live:
        print(f"{len(spots)} gold spots x {len(arms)} arm(s) = {len(spots) * len(arms)} coach runs "
              f"(about 1 model request each for alone, 3 to 5 for the others).\n"
              f"Nothing was called. Add --live to run it.")
        return
    RESULTS.mkdir(exist_ok=True)
    summaries = []
    for arm in arms:
        records = asyncio.run(run_arm(arm, spots, model=args.model))
        (RESULTS / f"{arm}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))
        summaries.append(summarize(arm, records))
        print(json.dumps(summaries[-1], indent=1), flush=True)
    (RESULTS / "summary.json").write_text(json.dumps(summaries, indent=1) + "\n")


if __name__ == "__main__":
    main()
