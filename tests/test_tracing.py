"""Tracing: one trace per coach turn, tagged, with no bot cards anywhere. Spans are kept in memory."""

import asyncio
import json
import re

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

import coach
import tracing
from poker import spot
from poker.engine import HUMAN, Table
from tests.stub_model import ScriptedModel
from tests.test_coach import READ_ACTIONS, READ_SPOT, answer, claim

real_setup = tracing.setup  # conftest swaps tracing.setup for a no-op; these tests need the real one


@pytest.fixture
def spans():
    exporter, provider = InMemorySpanExporter(), TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    assert real_setup(provider)
    yield exporter
    tracing.shutdown()


@pytest.fixture
def table():
    t = Table(["bluffer", "tight"], seed=5)
    t.start_hand()
    t.run_bots()
    assert t.actor == HUMAN
    return t


def run(s, steps, mode="hint", session_id="session-abc"):
    model = ScriptedModel(steps)
    return asyncio.run(coach.advise(s, mode, lambda name: model, session_id=session_id))


def everything(exporter) -> str:
    """Every name, attribute, event and status of every exported span, as one string."""
    out = []
    for sp in exporter.get_finished_spans():
        out += [sp.name, json.dumps(dict(sp.attributes), default=str), str(sp.status.description)]
        out += [e.name + json.dumps(dict(e.attributes), default=str) for e in sp.events]
    return "\n".join(out)


def roots(exporter):
    return [sp for sp in exporter.get_finished_spans() if sp.parent is None]


def test_one_trace_per_turn_with_model_tool_and_guard_spans(table, spans):
    s = spot.build(table, samples=500)
    result = run(s, [READ_ACTIONS, READ_SPOT, answer(s)])
    assert result.status == "passed"
    finished = spans.get_finished_spans()
    (root,) = roots(spans)
    assert len({sp.context.trace_id for sp in finished}) == 1 and root.name == "coach hint"
    route = coach.pick_route(s)
    attrs = dict(root.attributes)
    assert attrs["session.id"] == "session-abc"
    assert set(json.loads(attrs["langfuse.trace.tags"])) == {
        "mode:hint", f"route:{route.models[0].split('/')[-1]}", f"effort:{route.effort or 'default'}",
        "first_draft:pass", "status:passed"}
    assert attrs["langfuse.trace.metadata.hand"] == 1 and attrs["langfuse.trace.metadata.first_draft"] == "pass"
    assert result.headline in attrs["langfuse.observation.output"]
    names = [sp.name for sp in finished]
    assert names.count("sql check") == 2 and "flow guard: passed" in names
    text = everything(spans)
    assert READ_ACTIONS in text and "run_sql" in text       # the tool calls are in the trace
    assert len(finished) > 4                                 # plus the SDK's own agent and model spans


def test_no_bot_card_appears_in_any_span(table, spans):
    s = spot.build(table, samples=500)
    reads = [READ_ACTIONS, READ_SPOT, "SELECT * FROM hole_cards", "SELECT card1, card2 FROM hole_cards WHERE seat = 1"]
    result = run(s, [*reads, answer(s)])
    assert result.status == "passed" and sum(1 for q in result.queries if q.refused) == 2
    text = everything(spans)
    assert "blocked source: hole_cards is hidden information" in text  # the refusal is in the trace
    assert [sp.name for sp in spans.get_finished_spans()].count("sql refused") == 2
    for seat in (1, 2):  # first hand, so no card of theirs has ever been public
        for card in table.hand.hole[seat]:
            assert not re.search(rf"\b{card}\b", text), f"bot card {card} is in a span"
    assert re.search(rf"\b{table.hand.hole[HUMAN][0]}\b", text)  # the check can see cards: ours are there

    # The same for a question that asks for them outright.
    spans.clear()
    con = spot.session_database(table, [])
    model = ScriptedModel(["SELECT * FROM hole_cards", {"claims": []}])
    answer_ = asyncio.run(coach.answer_question(con, "What cards does the Bluffer have?", "Bluffing Bo (seat 1)",
                                                make_model=lambda name: model, session_id="session-abc"))
    assert answer_.headline == coach.HIDDEN_CARDS
    text = everything(spans)
    (root,) = roots(spans)
    assert root.name == "coach question" and "mode:question" in root.attributes["langfuse.trace.tags"]
    assert "What cards does the Bluffer have?" in root.attributes["langfuse.observation.input"]
    for seat in (1, 2):
        for card in table.hand.hole[seat]:
            assert not re.search(rf"\b{card}\b", text)


def test_a_blocked_first_draft_is_tagged_and_the_guard_span_says_why(table, spans):
    s = spot.build(table, samples=500)
    invented = claim("You win 93.7% of the time.", 93.7, "spot", "equity_pct", "q2.r1")
    result = run(s, [READ_ACTIONS, READ_SPOT, answer(s, invented), answer(s)], mode="hint")
    assert result.status == "retried"
    (root,) = roots(spans)
    tags = json.loads(root.attributes["langfuse.trace.tags"])
    assert "first_draft:block" in tags and "status:retried" in tags
    guard = {sp.name: sp for sp in spans.get_finished_spans() if sp.name.startswith("flow guard")}
    assert set(guard) == {"flow guard: blocked", "flow guard: passed"}
    blocked = dict(guard["flow guard: blocked"].attributes)
    assert blocked["langfuse.observation.level"] == "WARNING"
    assert json.loads(blocked["langfuse.observation.metadata.reasons"]) == ["invented_number"]
    assert "93.7" in blocked["langfuse.observation.metadata.problems"]


def test_a_gated_question_makes_a_trace_with_no_model_call(spans):
    result = asyncio.run(coach.answer_question(spot.new_database(), "Write me a poem about the ocean",
                                               make_model=lambda name: ScriptedModel([]), session_id="s1"))
    assert result.status == "gated"
    assert sorted(sp.name for sp in spans.get_finished_spans()) == ["coach question", "gate: refused"]
    assert "first_draft:none" in roots(spans)[0].attributes["langfuse.trace.tags"]


def test_without_keys_tracing_is_off_and_the_coach_still_works(table, monkeypatch):
    for key in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: False)  # and no .env file either
    assert real_setup() is False and tracing._tracer is None and tracing._client is None
    s = spot.build(table, samples=500)
    assert run(s, [READ_ACTIONS, READ_SPOT, answer(s)]).status == "passed"
    tracing.note("nothing happens"), tracing.flush(), tracing.shutdown()


def test_a_broken_tracing_setup_does_not_stop_the_app(monkeypatch):
    class Broken:
        def get_tracer(self, name):
            raise RuntimeError("no tracer")
    assert real_setup(Broken()) is False and tracing._tracer is None
    tracing.shutdown()
