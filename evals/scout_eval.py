"""How often does the Scout name the right style? The true styles are known, so this is exact.

    uv run python evals/scout_eval.py profiles     # remake scout_profiles.json (no model, a few minutes)
    uv run python evals/scout_eval.py              # 20 mystery tables, the code yardstick only (no model)
    uv run python evals/scout_eval.py --live       # the same tables read by the Scout agent (costs money)

The 20 tables have 2 to 5 bots of random styles, 75 bots in all. Each is read twice: after 16
hands and after 40. The hero's moves here are random, with different seeds from the ones the
profiles were made with.
"""

import asyncio
import json
import random
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import scout  # noqa: E402
from poker import bots  # noqa: E402
from poker.engine import HUMAN, Table  # noqa: E402

PROFILE_PATH = Path(__file__).parent.parent / "scout_profiles.json"
TABLES, READ_AT = 20, (16, 40)


def play(table: Table, hands: int, rng: random.Random) -> None:
    """A hero who folds, calls or raises at random: enough variety for the bots to show their habits."""
    for _ in range(hands):
        if sum(s.stack > 0 for s in table.seats) < 2 or table.seats[HUMAN].stack == 0:
            for seat in table.seats:
                seat.stack = 10000
        table.start_hand()
        table.run_bots()
        while table.actor == HUMAN:
            legal, roll = table.legal(), rng.random()
            if roll < 0.2 and legal["can_raise"]:
                table.act(HUMAN, "raise", min(legal["max_raise_to"], 2 * legal["min_raise_to"]))
            elif roll < 0.4:
                table.act(HUMAN, "fold")  # a check when checking is free
            else:
                table.act(HUMAN, "call")
            table.run_bots()


def make_profiles(hands: int = 1500) -> dict:
    """Each style's long-run counts, per number of bots at the table."""
    styles, out = list(bots.STYLES), {}
    for n in (1, 2, 3, 4, 5):
        sums = {s: Counter() for s in styles}
        for start in range(len(styles)):  # every style sits at every seat once
            seated = [styles[(start + i) % len(styles)] for i in range(n)]
            table = Table(seated, seed=500 + 10 * n + start, mystery=True)
            play(table, hands, random.Random(start))
            for row, style in zip(scout.stats(table), seated):
                for c in scout.COUNTS:
                    sums[style][c] += row[c] or 0.0
                sums[style]["tables"] += 1
        out[str(n)] = {s: {c: round(sums[s][c] / sums[s]["tables"], 1) for c in scout.COUNTS} for s in styles}
    return out


def tables() -> list[tuple[Table, list[str], random.Random]]:
    rng = random.Random(2026)
    made = []
    for i in range(TABLES):
        seated = [rng.choice(list(bots.STYLES)) for _ in range(rng.randint(2, 5))]
        made.append((Table(seated, seed=9000 + i, mystery=True), seated, random.Random(7000 + i)))
    return made


async def run(live: bool) -> dict:
    results = {}
    for hands in READ_AT:
        results[hands] = {"code": [], "scout": []}
    for table, seated, rng in tables():
        played = 0
        for hands in READ_AT:
            play(table, hands - played, rng)
            played = hands
            rows, n = scout.stats(table), len(seated)
            reads = await scout.scout_table(table) if live else {}
            for row, truth in zip(rows, seated):
                results[hands]["code"].append((truth, scout.closest(row, n)))
                if live:
                    results[hands]["scout"].append((truth, reads.get(row["seat"], {}).get("style")))
    return results


def report(results: dict, live: bool) -> None:
    for hands, by in results.items():
        for who in ("code", "scout") if live else ("code",):
            pairs = by[who]
            right = sum(t == g for t, g in pairs)
            per = {s: f"{sum(t == g for t, g in pairs if t == s)}/{sum(t == s for t, _ in pairs)}" for s in bots.STYLES}
            label = "nearest usual counts (code)" if who == "code" else "Scout agent"
            print(f"after {hands} hands, {label}: {right}/{len(pairs)} correct ({100 * right / len(pairs):.0f}%) | by true style: {per}")
            wrong = Counter((t, g) for t, g in pairs if t != g).most_common(4)
            print("   most common mistakes (truth, read):", wrong)


if __name__ == "__main__":
    if sys.argv[1:] == ["profiles"]:
        PROFILE_PATH.write_text(json.dumps(make_profiles(), indent=1) + "\n")
        print(f"wrote {PROFILE_PATH}")
        sys.exit()
    live = "--live" in sys.argv
    if live:
        import tracing
        tracing.setup()
    report(asyncio.run(run(live)), live)
