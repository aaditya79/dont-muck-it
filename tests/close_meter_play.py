"""The random play that found the 45 call spots where showdown equity against the price points the other way
from the call's EV (players still to act may fold or add chips). Shared by the test and the script that
recorded them, so both walk exactly the same hands."""

import random

from poker import bots, spot
from poker.engine import HUMAN, Table


def call_spots(want=None, samples=300):
    """Yield (table index, call index, spot or None) for every call decision; a spot is built only where `want` says."""
    rng = random.Random(7)
    for t in range(60):
        table, k = Table([rng.choice(list(bots.STYLES)) for _ in range(1 + t % 5)], seed=100 + t), 0
        for _ in range(8):
            table.start_hand()
            table.run_bots()
            while table.actor == HUMAN:
                lg = table.legal()
                if lg["to_call"]:
                    yield t, k, spot.build(table, [], samples=samples) if want is None or (t, k) in want else None
                    k += 1
                mv = rng.choice(["call", "call", "fold", "raise"] if lg["to_call"] else ["check", "check", "raise"])
                if mv == "raise" and lg["can_raise"]:
                    table.act(HUMAN, "raise", lg["min_raise_to"])
                elif mv == "fold" and lg["can_fold"]:
                    table.act(HUMAN, "fold")
                else:
                    table.act(HUMAN, "call" if lg["to_call"] else "check")
                table.run_bots()
