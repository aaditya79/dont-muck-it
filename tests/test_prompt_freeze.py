"""The hint and review prompts are byte-identical to the ones the a4659d9 evals measured.

The film study's `study` table (and the Ask fallback) changed coach.py and flow_guard.py after those runs. These
hashes were taken at a4659d9's coach.py, flow_guard.py and poker/spot.py, on eval spots that replay exactly, so a
change that reaches the hint or review prompt fails here.
"""
import hashlib

import coach
from evals import gold

FROZEN = {
    "g01:hint": "8719a0fa13f9124dc62cb11a2b66bfaf936e9315ad70a3461766b0265a82f793",
    "g01:review": "23ff58539ceffaa09869c292e35ea5919fd55e4339e3382d8e276f748c45c9ef",
    "g02:hint": "13738c3fcc3d2fd58ed2222be28200e62f56abca80e12cc4f860bde2db789a0a",
    "g02:review": "154f02fc7326a8b2107db8745af418c1da37923b1e36504b2b6eeca07924b14f",
    "g03:hint": "a1a777f760e2ce501aa2c76a31b4d2ca9ee9fde415bbcc3cb02016ff7923c8c1",
    "g03:review": "4b829b21b6f07713594a0b0c281188d635de36028f45f1e3f7cb3ce7d5a5cac1",
    "c01:hint": "a1a777f760e2ce501aa2c76a31b4d2ca9ee9fde415bbcc3cb02016ff7923c8c1",
    "c01:review": "4b829b21b6f07713594a0b0c281188d635de36028f45f1e3f7cb3ce7d5a5cac1",
}


def test_hint_and_review_prompts_are_byte_identical_to_the_evaluated_ones():
    wrap = lambda c: type("Wrapper", (), {"context": c})()  # what the SDK passes: an object with .context
    now = {}
    for g in gold.load("gold")[:3] + gold.load("close")[:1]:
        _, s = gold.solve(g)
        for mode in ("hint", "review"):
            text = coach.instructions(wrap(coach.CoachContext(s, mode, coach.Ledger(s.con))), None)
            now[f"{g['id']}:{mode}"] = hashlib.sha256(text.encode()).hexdigest()
    assert now == FROZEN
