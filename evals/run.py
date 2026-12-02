"""Run the gold spots through three arms and count what went wrong.

  alone     The model sees the spot in words and picks a move. No tools, no guard.
  text2sql  The coach with its SQL tool, but nothing checks the answer.
  full      The whole system: SQL tool, flow guard, one retry, code template.

Wrong-move rate is compared between `alone` and `text2sql` only. In `full` the guard forces
the move to be code's best move, so its wrong-move rate is 0 by construction; what `full`
reports is how often the first draft was blocked (and why), how often code had to write the
answer, and how many invented numbers were caught.

Every spot runs `--repeats` times (default 3) in every arm, so the report has pass@1 (the
share of single runs that pass) and pass^3 (the share of spots where all 3 runs pass).
"Pass" is: the right move (alone, text2sql), or a first draft the guard let through (full).

Each run writes to its own folder, evals/results/<run_id>/, and never to an existing one.
Every record carries the run id, time, git commit, model, effort, arm, spot id and repeat.

    uv run python evals/run.py                      # shows the plan; calls no model
    uv run python evals/run.py --live               # 60 spots x 3 arms x 3 repeats (costs money)
    uv run python evals/run.py --live --limit 5 --repeats 1
"""

import argparse
import asyncio
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from collections import Counter
from pathlib import Path
from typing import Callable, Literal

sys.path.insert(0, str(Path(__file__).parent.parent))

from agents import Agent, Runner  # noqa: E402
from agents.models.interface import Model  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

import coach  # noqa: E402
import flow_guard  # noqa: E402
import tracing  # noqa: E402
from evals import gold  # noqa: E402
from poker import spot  # noqa: E402
from poker.engine import Table  # noqa: E402

ARMS = ("alone", "text2sql", "full")
RESULTS = Path(__file__).parent / "results"
PARALLEL = 3  # runs at a time: the same cap the coach uses, so no run sits waiting inside its timer
# How often each kind of move was recommended over 13,685 decisions of a player following the solver
# (docs/all_in_margin.md, the 3 BB margin run). The gold set has more all-ins than this, so the
# overall wrong-move rate is also given reweighted to this mix. Runs from before Dec 2 used an older mix.
NATURAL_MIX = {"all in": 820, "raise": 7630, "call": 1581, "fold": 1692, "check": 1962}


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
        ctx.tokens["backoff_seconds"] += wait
        try:
            async with coach.model_slot(ctx):
                result = await Runner.run(agent, prompt, context=ctx, max_turns=coach.MAX_TURNS, hooks=coach._CountTokens())
            return result.final_output
        except Exception as e:
            last = e
            coach.count_provider_error(ctx, e)
    raise last


def _base(g: dict, arm: str, model: str | None, started: float, ctx: coach.CoachContext | None) -> dict:
    e = g["expect"]
    return {"id": g["id"], "arm": arm, "bots": len(g["bots"]), "street": e["street"], "best_kind": e["best_kind"],
            "best_move": e["best_move"], "gap_bb": e["gap_bb"], "model": model,
            "effort": None, "seconds": round(time.perf_counter() - started, 2),
            "model_requests": 0, "input_tokens": 0, "output_tokens": 0, "provider_errors": 0, "rate_limited": 0,
            "request_seconds": 0, "queue_seconds": 0, "backoff_seconds": 0, **(ctx.tokens if ctx else {})}


TRACE_SESSION: str | None = None  # set by main(): groups a run's traces in Langfuse


async def run_alone(g: dict, make_model: Callable[[str], Model], model: str) -> dict:
    started = time.perf_counter()
    table, s = gold.solve(g)
    prompt, ctx = in_words(table, s), coach.CoachContext(s, "hint", flow_guard.Ledger(s.con))
    try:
        with tracing.turn("eval alone", TRACE_SESSION, s.info.hand, model.split("/")[-1], None, prompt) as trace:
            out = await _run(Agent(name="Coach", model=make_model(model), instructions=ALONE, output_type=Pick), prompt, ctx)
            trace.finish("none", "answered", {"spot": g["id"], "move": out.move})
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
        with tracing.turn("eval text2sql", TRACE_SESSION, s.info.hand, model.split("/")[-1], None, g["id"]) as trace:
            out = await _run(agent, "Give your hint for this spot.", ctx)
            trace.finish("none", "answered", {"spot": g["id"], "move": out.move})
    except Exception as e:
        return {**_base(g, "text2sql", model, started, ctx), "answered": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
    verdict = flow_guard.check_advice(s, ctx.ledger, out.move, out.raise_to_bb, out.claims)  # counted, not enforced
    reasons = Counter(p.reason for p in verdict.problems)
    return {**_base(g, "text2sql", model, started, ctx), "answered": True, "error": None,
            "move": out.move, "raise_to_bb": out.raise_to_bb, "wrong_move": not verdict.move_ok,
            "would_be_blocked": not verdict.clean, "reasons": dict(reasons), "claims": len(out.claims),
            "problems": [{"reason": p.reason, "said": p.said, "cited": p.cited, "detail": p.detail} for p in verdict.problems],
            "answer": [c.model_dump() for c in out.claims],  # kept so the guard can be rerun on it without a model
            "claims_that_fail": len(out.claims) - len(verdict.verified), "queries": len(ctx.ledger.queries),
            "refused_queries": sum(1 for q in ctx.ledger.queries if q.refused)}


async def run_full(g: dict, make_model: Callable[[str], Model] | None, model: str | None = None) -> dict:
    started = time.perf_counter()
    _, s = gold.solve(g)
    result = await coach.advise(s, "hint", make_model, session_id=TRACE_SESSION)
    record = result.record()
    return {**_base(g, "full", record["model"], started, None), **record, "id": g["id"], "arm": "full",
            "answered": True, "move": result.move, "raise_to_bb": result.raise_to_bb,
            "wrong_move": not s.is_best(result.move, result.raise_to_bb)}


RUNNERS = {"alone": run_alone, "text2sql": run_text2sql, "full": run_full}
PASSED = {  # what "pass" means in each arm
    "alone": lambda r: not r["wrong_move"],
    "text2sql": lambda r: not r["wrong_move"],
    "full": lambda r: r["status"] == "passed",
}


async def run_arm(arm: str, spots: list[dict], make_model=None, model: str = coach.MODEL,
                  repeats: int = 1, stamp: dict | None = None) -> list[dict]:
    """Every spot `repeats` times. `stamp` (run id, time, commit) is put on every record."""
    make_model, gate = make_model or coach.litellm_model, asyncio.Semaphore(PARALLEL)

    async def one(g: dict, repeat: int) -> dict:
        waiting = time.perf_counter()
        async with gate:  # the wait for a turn is kept out of `seconds` and recorded on its own
            waited = round(time.perf_counter() - waiting, 2)
            record = await RUNNERS[arm](g, make_model, model)
        return {**(stamp or {}), "repeat": repeat, **record, "waited_for_turn_seconds": waited}

    return list(await asyncio.gather(*(one(g, k) for g in spots for k in range(1, repeats + 1))))


# ---- counting ----------------------------------------------------------------------

def _rate(rows: list[dict], key) -> str:
    hits = sum(1 for r in rows if key(r))
    return f"{hits}/{len(rows)} ({100 * hits / len(rows):.0f}%)" if rows else "0/0"


def cost_usd(records: list[dict]) -> float | None:
    """List-price cost of the tokens, from LiteLLM's price table. A run that fell back to the
    other model is priced at the model that answered."""
    try:
        import litellm
        total = 0.0
        for r in records:
            price = litellm.model_cost[r["model"] or coach.FAST_MODEL]
            total += r["input_tokens"] * price["input_cost_per_token"] + r["output_tokens"] * price["output_cost_per_token"]
        return round(total, 2)
    except Exception:
        return None


def _median(values) -> float | None:
    values = sorted(values)
    return values[len(values) // 2] if values else None


def _reweighted(done: list[dict]) -> str | None:
    """The wrong-move rate if the kinds of best move came up as often as they do in play."""
    kinds = {k: [r for r in done if r["best_kind"] == k] for k in NATURAL_MIX}
    if not all(kinds.values()):
        return None  # a kind with no spots can't be reweighted
    rate = sum(NATURAL_MIX[k] * sum(r["wrong_move"] for r in rows) / len(rows) for k, rows in kinds.items())
    return f"{100 * rate / sum(NATURAL_MIX.values()):.0f}%"


def summarize(arm: str, records: list[dict]) -> dict:
    done = [r for r in records if r["answered"]]
    seconds = sorted(r["seconds"] for r in records)
    by_spot: dict[str, list[dict]] = {}
    for r in records:
        by_spot.setdefault(r["id"], []).append(r)
    k = max((len(rows) for rows in by_spot.values()), default=0)
    passed = lambda r: r["answered"] and PASSED[arm](r)  # noqa: E731
    out = {"arm": arm, "spots": len(by_spot), "repeats": k, "runs": len(records), "answered": len(done),
           "pass_means": {"alone": "right move", "text2sql": "right move", "full": "first draft not blocked"}[arm],
           "pass@1": _rate(records, passed),
           f"pass^{k}": _rate(list(by_spot.values()), lambda rows: all(passed(r) for r in rows)),
           "model_requests": sum(r["model_requests"] for r in records),
           "input_tokens": sum(r["input_tokens"] for r in records),
           "output_tokens": sum(r["output_tokens"] for r in records),
           "cost_usd": cost_usd(records),
           "seconds_median": seconds[len(seconds) // 2] if seconds else None,
           "seconds_max": seconds[-1] if seconds else None,
           # where the seconds went: inside model requests, waiting for a model slot, or backing off
           "request_seconds_median": _median(r["request_seconds"] for r in records),
           "queue_seconds_median": _median(r["queue_seconds"] for r in records),
           "queue_seconds_max": max((r["queue_seconds"] for r in records), default=None),
           "backoff_seconds_total": sum(r["backoff_seconds"] for r in records),
           "provider_errors": sum(r["provider_errors"] for r in records),
           "rate_limited_429": sum(r["rate_limited"] for r in records)}
    if arm in ("alone", "text2sql"):
        out["wrong_move_rate"] = _rate(done, lambda r: r["wrong_move"])
        out["wrong_move_rate_natural_mix"] = _reweighted(done)
        out["wrong_move_by_best_kind"] = {kind: _rate([r for r in done if r["best_kind"] == kind], lambda r: r["wrong_move"])
                                          for kind in sorted({r["best_kind"] for r in done})}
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
        out["wrong_rows_caught"] = sum(r.get("wrong_rows_caught", 0) for r in done)  # 0 for runs from before the check
        out["by_route"] = dict(Counter(f"{r['route']}:{r['model'] and r['model'].split('/')[-1]}:{r['effort']}:{r['status']}"
                                       for r in done))
        routes = sorted({(r["route"], r["model"], r["effort"]) for r in done}, key=str)
        out["latency_by_route"] = {
            f"{route}:{model and model.split('/')[-1]}:{effort}": {
                "runs": len(rows), "first_draft_pass": _rate(rows, lambda r: r["status"] == "passed"),
                "seconds_median": _median(r["seconds"] for r in rows), "seconds_max": max(r["seconds"] for r in rows),
                "request_seconds_median": _median(r["request_seconds"] for r in rows),
                "queue_seconds_max": max(r["queue_seconds"] for r in rows)}
            for route, model, effort in routes
            for rows in [[r for r in done if (r["route"], r["model"], r["effort"]) == (route, model, effort)]]}
    return out


# ---- one run, in its own folder ----------------------------------------------------

def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, cwd=Path(__file__).parent).stdout.strip()


def new_run(results: Path = RESULTS) -> tuple[Path, dict]:
    """A fresh folder and the stamp for its records. An existing folder is never reused."""
    now = datetime.now(timezone.utc)
    commit = _git("rev-parse", "--short", "HEAD") or "nogit"
    run_id = f"{now:%Y%m%d-%H%M%S}-{commit}"
    folder = results / run_id
    folder.mkdir(parents=True, exist_ok=False)  # raises rather than write over an earlier run
    return folder, {"run_id": run_id, "timestamp": now.isoformat(timespec="seconds"), "git_commit": commit,
                    "git_dirty": bool(_git("status", "--porcelain", "--untracked-files=no"))}


class Unfinished(Exception):
    """A run that didn't reach the end must not be summarized as if it had."""


MANUAL = "set manually after the run (runner predates status marking)"


def finish(folder: Path, wall_seconds: dict) -> None:
    """Mark the run complete. Only a complete run can be summarized."""
    meta = json.loads((folder / "meta.json").read_text())
    meta.update(status="complete", completion="runner", wall_seconds=wall_seconds,
                ended=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    (folder / "meta.json").write_text(json.dumps(meta, indent=1) + "\n")


def finish_by_hand(folder: Path) -> dict:
    """For a run made before the runner marked its own runs: mark it complete, with the evidence.

    Refuses unless every arm's file holds every record. The end time is when the last record
    file was written.
    """
    meta = json.loads((folder / "meta.json").read_text())
    if meta.get("status"):
        raise Unfinished(f"{folder.name} already has status {meta['status']!r}; it is not marked by hand.")
    files = {arm: folder / f"{arm}.jsonl" for arm in meta["arms"]}
    counts = {arm: len(f.read_text().splitlines()) if f.exists() else 0 for arm, f in files.items()}
    expected = meta["spots"] * meta["repeats"]
    if any(n != expected for n in counts.values()):
        raise Unfinished(f"{folder.name}: records per arm are {counts}, not {expected} each.")
    last = datetime.fromtimestamp(max(f.stat().st_mtime for f in files.values()), timezone.utc).isoformat(timespec="seconds")
    meta.update(status="complete", completion=MANUAL, ended=last,
                completion_evidence={"last_record_written": last, "records_per_arm": counts,
                                     "records_expected_per_arm": expected})
    (folder / "meta.json").write_text(json.dumps(meta, indent=1) + "\n")
    return meta


def summarize_run(folder: Path) -> list[dict]:
    """Write summary.json and report.md for a finished run, from its own records."""
    meta = json.loads((folder / "meta.json").read_text())
    if meta.get("status") != "complete" or not meta.get("ended"):
        raise Unfinished(f"{folder.name} is not marked complete in meta.json, so there is no report for it.")
    summaries = []
    for arm in meta["arms"]:
        records = [json.loads(line) for line in (folder / f"{arm}.jsonl").read_text().splitlines()]
        if len(records) != meta["spots"] * meta["repeats"]:
            raise Unfinished(f"{folder.name}: {arm} has {len(records)} records, not {meta['spots'] * meta['repeats']}.")
        summaries.append({**summarize(arm, records), "wall_seconds": meta.get("wall_seconds", {}).get(arm)})
    (folder / "summary.json").write_text(json.dumps({**meta, "arms_summary": summaries}, indent=1) + "\n")
    (folder / "report.md").write_text(report(meta, meta, summaries))
    return summaries


def report(stamp: dict, args: dict, summaries: list[dict]) -> str:
    lines = [f"# Eval run {stamp['run_id']}", "",
             f"- When: {stamp['timestamp']} to {stamp['ended']} (UTC), complete",
             f"- Completion: {stamp.get('completion', 'runner')}"
             + (f". Evidence: {json.dumps(stamp['completion_evidence'])}" if stamp.get("completion_evidence") else ""),
             f"- Code: commit {stamp['git_commit']}" + (" with uncommitted changes" if stamp["git_dirty"] else ""),
             f"- Spots: {args['spots']} of the {args['set']} set, {args['repeats']} run(s) each, {args['parallel']} at a time, arms one after another",
             f"- Langfuse session: {args['langfuse_session'] or 'not traced'}",
             f"- Models: {args['model']} for alone and text2sql; the coach's own routing for full "
             f"(close spots at {coach.CLOSE_EFFORT} effort)", ""]
    for s in summaries:
        lines += [f"## {s['arm']}", ""] + [f"- {k}: {json.dumps(v) if isinstance(v, dict) else v}"
                                           for k, v in s.items() if k != "arm"] + [""]
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--live", action="store_true", help="call the real models (costs money)")
    ap.add_argument("--arm", choices=(*ARMS, "all"), default="all")
    ap.add_argument("--limit", type=int, help="only the first N spots")
    ap.add_argument("--repeats", type=int, default=3, help="runs per spot (default 3, for pass^3)")
    ap.add_argument("--model", default=coach.MODEL, help="model for the alone and text2sql arms")
    ap.add_argument("--set", choices=("gold", "close"), default="gold",
                    help="close: 10 spots under 1 BB apart, full arm only (pass rate and latency, no right or wrong)")
    ap.add_argument("--trace", action="store_true", help="send traces to Langfuse (needs the keys)")
    ap.add_argument("--mark-complete", metavar="RUN_ID",
                    help="for a run from before the runner marked its runs: check its records, mark it, write its report")
    ap.add_argument("--report", metavar="RUN_ID", help="rewrite the summary and report of a finished run; no model calls")
    args = ap.parse_args()
    if args.mark_complete:
        print(json.dumps(finish_by_hand(RESULTS / args.mark_complete)["completion_evidence"], indent=1))
        args.report = args.mark_complete
    if args.report:
        print(json.dumps(summarize_run(RESULTS / args.report), indent=1))
        return
    arms = ("full",) if args.set == "close" else ARMS if args.arm == "all" else (args.arm,)
    spots = gold.load(args.set)[: args.limit]
    runs = len(spots) * len(arms) * args.repeats
    if not args.live:
        print(f"{len(spots)} gold spots x {len(arms)} arm(s) x {args.repeats} repeat(s) = {runs} coach runs "
              f"(about 1 model request each for alone, 3 to 5 for the others).\n"
              f"Nothing was called. Add --live to run it.")
        return
    folder, stamp = new_run()
    global TRACE_SESSION
    traced = args.trace and tracing.setup()
    TRACE_SESSION = f"eval-{stamp['run_id']}" if traced else None
    plan = {"set": args.set, "spots": len(spots), "repeats": args.repeats, "arms": list(arms), "model": args.model,
            "close_effort": coach.CLOSE_EFFORT, "parallel": PARALLEL, "langfuse_session": TRACE_SESSION,
            "spot_ids": [g["id"] for g in spots]}
    (folder / "meta.json").write_text(json.dumps({**stamp, **plan, "status": "running"}, indent=1) + "\n")
    walls = {}

    async def every_arm() -> None:  # one event loop for the whole run; the arms go one after another
        for arm in arms:
            started = time.perf_counter()
            records = await run_arm(arm, spots, model=args.model, repeats=args.repeats, stamp=stamp)
            (folder / f"{arm}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))
            walls[arm] = round(time.perf_counter() - started, 1)
            print(json.dumps({**summarize(arm, records), "wall_seconds": walls[arm]}, indent=1), flush=True)

    asyncio.run(every_arm())
    tracing.shutdown()
    finish(folder, walls)
    summarize_run(folder)
    print(f"\nResults are in {folder}")


if __name__ == "__main__":
    main()
