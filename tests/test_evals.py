"""The gold set replays exactly, and the three eval arms count the right things. Scripted models only."""

import asyncio
import copy
import json
import subprocess
import sys

import pytest

import coach
from evals import gold, run
from poker import spot
from tests.stub_model import ScriptedModel
from tests.test_coach import READ_ACTIONS, READ_SPOT, answer, claim

GOLD = gold.load()


def test_the_set_is_what_was_asked_for():
    assert len(GOLD) == 60 and len({g["id"] for g in GOLD}) == 60
    assert all(g["expect"]["gap_bb"] >= gold.MIN_GAP_BB for g in GOLD)
    assert {len(g["bots"]) for g in GOLD} == {1, 2, 3, 4, 5}
    assert {g["expect"]["best_kind"] for g in GOLD} == {"fold", "check", "call", "raise", "all in"}
    # Session-dependent state is stored with each spot, and most spots do depend on it.
    assert all({"shove_hands", "hero_shove_rate", "stacks"} <= set(g["expect"]) for g in GOLD)
    assert sum(g["expect"]["hero_shove_rate"] > 0 for g in GOLD) >= 30


@pytest.mark.parametrize("g", GOLD[::6], ids=lambda g: g["id"])
def test_a_gold_spot_replays_to_the_same_spot(g):
    table, s = gold.solve(g)  # raises gold.Changed if anything differs
    assert list(table.shove_hands) == g["expect"]["shove_hands"]
    assert spot.describe(s.best) == g["expect"]["best_move"] and s.gap_bb >= gold.MIN_GAP_BB
    again = spot.Spot(s.info, seed=gold.SECOND_SEED)  # the same best move under a second seed
    assert spot.describe(again.best) == g["expect"]["best_move"]


def test_every_gold_spot_replays_its_session():
    for g in GOLD:  # no solving here, so all 60 take about a second
        table = gold.replay(g)
        e = g["expect"]
        assert (table.hand.number, list(table.hand.hole[0]), list(table.shove_hands)) == (e["hand"], e["hero"], e["shove_hands"])
        assert [seat.stack for seat in table.seats] == e["stacks"]


def test_a_changed_spot_is_noticed():
    g = copy.deepcopy(next(g for g in GOLD if g["expect"]["shove_hands"][0] > 0))
    g["expect"]["shove_hands"][0] -= 1  # as if the bots had counted differently
    with pytest.raises(gold.Changed, match="shove_hands"):
        gold.solve(g)
    g = copy.deepcopy(GOLD[0])
    g["expect"]["best_move"] = "something else"
    with pytest.raises(gold.Changed, match="best_move"):
        gold.solve(g)


# ---- the arms --------------------------------------------------------------------------

SPOT = GOLD[0]


def models(*scripts):
    made = [ScriptedModel(steps) for steps in scripts]
    queue = list(made)
    return made, lambda name: queue.pop(0)


def solved():
    return gold.solve(SPOT)


def wrong_pick(s):
    worst = max(s.actions, key=lambda a: a["rank"])
    return {"move": worst["move"], "raise_to_bb": worst["raise_to_bb"]}


def test_alone_sees_words_and_no_tables():
    table, s = solved()
    right = {"move": s.best["move"], "raise_to_bb": s.best["raise_to_bb"],
             "reasons": [f"The pot is {spot.bb(s.info.pot)} BB.", "You win 61.5% of the time here."]}
    made, make = models([right], [{**wrong_pick(s), "reasons": ["It feels right."]}])
    first, second = asyncio.run(run.run_arm("alone", [SPOT, SPOT], make, "some-model"))
    assert first["wrong_move"] is False and first["unsourced_numbers"] == 1 and first["answers_with_unsourced_numbers"]
    assert second["wrong_move"] is True and second["unsourced_numbers"] == 0
    shown = made[0].calls[0]["input"]
    assert " ".join(s.info.hero) in shown and "Your legal moves: " in shown
    assert str(s.best["ev_bb"]) not in shown and "ev_bb" not in shown and "run_sql" not in made[0].calls[0]["system"]
    for seat, cards in table.hand.hole.items():
        if seat:
            assert not any(f" {card}" in shown for card in cards if card not in s.info.board)
    summary = run.summarize("alone", [first, second])
    assert summary["wrong_move_rate"] == "1/2 (50%)" and summary["answers_with_unsourced_numbers"] == "1/2 (50%)"
    assert summary["wrong_move_by_best_kind"] == {SPOT["expect"]["best_kind"]: "1/2 (50%)"}


def test_text2sql_counts_what_the_guard_would_have_blocked_but_does_not_block():
    _, s = solved()
    invented = claim("You win 93.7% of the time.", 93.7, "spot", "equity_pct", "q2.r1")
    bad = {**answer(s, invented), **wrong_pick(s)}
    made, make = models([READ_ACTIONS, READ_SPOT, answer(s)], [READ_ACTIONS, READ_SPOT, bad])
    good, wrong = asyncio.run(run.run_arm("text2sql", [SPOT, SPOT], make, "some-model"))
    assert (good["wrong_move"], good["would_be_blocked"], good["claims_that_fail"]) == (False, False, 0)
    assert wrong["wrong_move"] and wrong["would_be_blocked"] and wrong["move"] == bad["move"]  # the wrong move got through
    assert wrong["reasons"] == {"wrong_move": 1, "invented_number": 1} and wrong["claims_that_fail"] == 1
    assert len(made[1].calls) == 3  # no retry: nothing told the model it was wrong
    summary = run.summarize("text2sql", [good, wrong])
    assert summary["wrong_move_rate"] == "1/2 (50%)" and summary["answers_the_guard_would_block"] == "1/2 (50%)"
    assert summary["reasons"] == {"wrong_move": 1, "invented_number": 1}


def test_full_never_shows_a_wrong_move_and_reports_what_it_blocked():
    _, s = solved()
    invented = claim("You win 93.7% of the time.", 93.7, "spot", "equity_pct", "q2.r1")
    bad = {**answer(s), **wrong_pick(s)}
    scripts = {  # by model name, so the route's fallback model is never needed
        "clean": [READ_ACTIONS, READ_SPOT, answer(s)],
        "retry": [READ_ACTIONS, READ_SPOT, answer(s, invented), answer(s)],
        "stuck": [READ_ACTIONS, READ_SPOT, bad, bad],
    }
    records = []
    for steps in scripts.values():
        model = ScriptedModel(steps)
        records += asyncio.run(run.run_arm("full", [SPOT], lambda name: model))
    assert [r["status"] for r in records] == ["passed", "retried", "template"]
    assert not any(r["wrong_move"] for r in records)
    summary = run.summarize("full", records)
    assert summary["wrong_moves_shown"] == "0/3 (0%)" and summary["first_draft_block_rate"] == "2/3 (67%)"
    assert summary["first_draft_reasons"] == {"invented_number": 1, "wrong_move": 1}
    assert summary["template_fallback_rate"] == "1/3 (33%)"
    assert (summary["invented_numbers_caught"], summary["wrong_moves_caught"]) == (1, 2)
    assert "wrong_move_rate" not in summary  # not compared: it is 0 by construction
    assert summary["pass@1"] == "1/3 (33%)" and summary["pass_means"] == "first draft not blocked"


def test_repeats_give_pass_at_1_and_pass_to_the_k():
    _, s = solved()
    right = {"move": s.best["move"], "raise_to_bb": s.best["raise_to_bb"], "reasons": ["Fine."]}
    wrong = {**wrong_pick(s), "reasons": ["Hm."]}
    other = GOLD[1]
    _, s2 = gold.solve(other)
    right2 = {"move": s2.best["move"], "raise_to_bb": s2.best["raise_to_bb"], "reasons": ["Fine."]}
    # Spot 1 passes 2 of 3 times, spot 2 passes 3 of 3.
    made, make = models([right], [wrong], [right], [right2], [right2], [right2])
    stamp = {"run_id": "r1", "timestamp": "t", "git_commit": "abc1234", "git_dirty": False}
    records = asyncio.run(run.run_arm("alone", [SPOT, other], make, "some-model", repeats=3, stamp=stamp))
    assert [(r["id"], r["repeat"]) for r in records] == [(SPOT["id"], 1), (SPOT["id"], 2), (SPOT["id"], 3),
                                                         (other["id"], 1), (other["id"], 2), (other["id"], 3)]
    for r in records:  # every record says which run, commit, model, effort, arm, spot and repeat it is
        assert {"run_id", "timestamp", "git_commit", "model", "effort", "arm", "id", "repeat"} <= set(r)
        assert (r["run_id"], r["git_commit"], r["model"], r["arm"]) == ("r1", "abc1234", "some-model", "alone")
    summary = run.summarize("alone", records)
    assert (summary["spots"], summary["repeats"], summary["runs"]) == (2, 3, 6)
    assert summary["pass@1"] == "5/6 (83%)" and summary["pass^3"] == "1/2 (50%)"


def test_the_wrong_move_rate_is_also_given_for_the_natural_mix():
    def rows(kind, n, wrong):
        return [{"id": f"{kind}{i}", "answered": True, "best_kind": kind, "wrong_move": i < wrong, "seconds": 1.0,
                 "model_requests": 1, "input_tokens": 0, "output_tokens": 0, "provider_errors": 0, "rate_limited": 0,
                 "request_seconds": 1.0, "queue_seconds": 0, "backoff_seconds": 0,
                 "answers_with_unsourced_numbers": False} for i in range(n)]
    # All in is wrong every time and is a third of this set, but only 820 of 13,685 decisions in play.
    records = rows("all in", 4, 4) + rows("raise", 2, 0) + rows("call", 2, 0) + rows("fold", 2, 1) + rows("check", 2, 0)
    summary = run.summarize("alone", records)
    assert summary["wrong_move_rate"] == "5/12 (42%)"
    assert summary["wrong_move_rate_natural_mix"] == f"{100 * (820 * 1.0 + 1692 * 0.5) / 13685:.0f}%" == "12%"
    assert summary["wrong_move_by_best_kind"]["all in"] == "4/4 (100%)"
    assert run.summarize("alone", rows("call", 2, 1))["wrong_move_rate_natural_mix"] is None  # kinds missing


def test_a_run_never_writes_into_an_earlier_runs_folder(tmp_path, monkeypatch):
    folder, stamp = run.new_run(tmp_path)
    assert folder == tmp_path / stamp["run_id"] and folder.is_dir()
    assert stamp["run_id"].endswith(stamp["git_commit"]) and stamp["timestamp"].endswith("+00:00")

    same_second = run.datetime.fromisoformat(stamp["timestamp"])

    class Frozen:  # the same second and commit again: the same run id
        @staticmethod
        def now(tz):
            return same_second
    monkeypatch.setattr(run, "datetime", Frozen)
    with pytest.raises(FileExistsError):
        run.new_run(tmp_path)


def test_rate_limits_are_counted():
    made, make = models([RuntimeError("429 RESOURCE_EXHAUSTED"), RuntimeError("503"), {"move": "fold", "raise_to_bb": None, "reasons": []}])
    (record,) = asyncio.run(run.run_arm("alone", [SPOT], lambda name: made[0], "some-model"))
    assert record["answered"] and (record["provider_errors"], record["rate_limited"]) == (2, 1)
    assert run.summarize("alone", [record])["rate_limited_429"] == 1


def test_a_model_failure_is_recorded_not_raised():
    made, make = models([RuntimeError("429")] * 3)
    (record,) = asyncio.run(run.run_arm("alone", [SPOT], make, "some-model"))
    assert record["answered"] is False and record["error"].startswith("RuntimeError: 429")
    assert run.summarize("alone", [record])["answered"] == 0


def test_the_runner_calls_nothing_without_live():
    out = subprocess.run([sys.executable, "evals/run.py", "--limit", "5"], capture_output=True, text=True, check=True).stdout
    assert "5 gold spots x 3 arm(s) x 3 repeat(s) = 45 coach runs" in out and "Nothing was called" in out


def test_only_a_complete_run_gets_a_report(tmp_path):
    folder, stamp = run.new_run(tmp_path)
    saved = run.RESULTS / "20261202-013618-7ac07e0" / "alone.jsonl"   # one real record from a saved run
    record = {**json.loads(saved.read_text().splitlines()[0]), **stamp}
    meta = {**stamp, "set": "gold", "spots": 1, "repeats": 1, "arms": ["alone"], "model": "m", "parallel": 3,
            "langfuse_session": None, "status": "running"}
    (folder / "meta.json").write_text(json.dumps(meta))
    (folder / "alone.jsonl").write_text(json.dumps(record) + "\n")
    with pytest.raises(run.Unfinished, match="not marked complete"):
        run.summarize_run(folder)
    assert not (folder / "report.md").exists()

    run.finish(folder, {"alone": 1.2})
    done = json.loads((folder / "meta.json").read_text())
    assert done["status"] == "complete" and done["ended"] >= done["timestamp"]
    assert done["completion"] == "runner" and "- Completion: runner" in run.report(done, done, [])
    (summary,) = run.summarize_run(folder)
    assert summary["runs"] == 1 and summary["wall_seconds"] == 1.2
    assert f"to {done['ended']} (UTC), complete" in (folder / "report.md").read_text()

    (folder / "alone.jsonl").write_text("")               # records missing: still no report
    with pytest.raises(run.Unfinished, match="0 records"):
        run.summarize_run(folder)


def test_an_older_run_can_be_marked_by_hand_with_its_evidence(tmp_path):
    folder, stamp = run.new_run(tmp_path)
    saved = run.RESULTS / "20261202-013618-7ac07e0" / "alone.jsonl"
    record = json.dumps({**json.loads(saved.read_text().splitlines()[0]), **stamp})
    meta = {**stamp, "set": "gold", "spots": 1, "repeats": 2, "arms": ["alone"], "model": "m", "parallel": 3,
            "langfuse_session": None}                      # no status: written by the old runner
    (folder / "meta.json").write_text(json.dumps(meta))
    (folder / "alone.jsonl").write_text(record + "\n")
    with pytest.raises(run.Unfinished, match="not 2 each"):  # one record short: not marked
        run.finish_by_hand(folder)
    assert "status" not in json.loads((folder / "meta.json").read_text())

    (folder / "alone.jsonl").write_text(record + "\n" + record + "\n")
    done = run.finish_by_hand(folder)
    assert done["status"] == "complete" and done["completion"] == run.MANUAL
    assert done["completion_evidence"] == {"last_record_written": done["ended"], "records_per_arm": {"alone": 2},
                                           "records_expected_per_arm": 2}
    run.summarize_run(folder)
    text = (folder / "report.md").read_text()
    assert "- Completion: set manually after the run (runner predates status marking). Evidence:" in text
    with pytest.raises(run.Unfinished, match="already has status"):
        run.finish_by_hand(folder)
