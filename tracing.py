"""Tracing to Langfuse: one trace per coach turn.

Inside a trace: the model calls and run_sql tool calls (recorded by the OpenAI Agents SDK
instrumentation), plus spans written here for each SQL check (refused or not) and each
flow guard verdict. The trace carries the app's session ID, so Langfuse's Sessions view
groups a player's turns, and tags for mode, route, effort, and first-draft pass or block.

Keys come from the environment: LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_HOST
(a local .env file is read with python-dotenv; in production Secret Manager sets them).
With no keys, tracing is off and everything here does nothing.

Nothing in a trace can hold a bot's hole cards: the model never receives them (the flow
guard refuses the query), and the spans written here hold only SQL text, counts and
verdicts. tests/test_tracing.py checks every exported span.
"""

import json
import logging
import os
from contextlib import contextmanager

log = logging.getLogger("tracing")
_tracer = None   # an OpenTelemetry tracer when tracing is on
_client = None   # the Langfuse client, when the keys are set

SESSION, TAGS, NAME = "session.id", "langfuse.trace.tags", "langfuse.trace.name"
INPUT, OUTPUT, LEVEL = "langfuse.observation.input", "langfuse.observation.output", "langfuse.observation.level"
META = "langfuse.trace.metadata."


def setup(provider=None) -> bool:
    """Turn tracing on if the Langfuse keys are set. Returns whether it is on.

    Tests pass their own OpenTelemetry `provider` to collect spans in memory; then nothing
    is sent anywhere.
    """
    global _tracer, _client
    if _tracer:
        return True
    try:
        if provider is None:
            from dotenv import load_dotenv
            load_dotenv()
            public, secret = os.environ.get("LANGFUSE_PUBLIC_KEY"), os.environ.get("LANGFUSE_SECRET_KEY")
            if not (public and secret):
                log.info("Langfuse keys are not set: tracing is off.")
                return False
            from langfuse import Langfuse
            from opentelemetry.sdk.trace import TracerProvider
            provider = TracerProvider()  # our own provider, not the global one
            host = os.environ.get("LANGFUSE_HOST") or os.environ.get("LANGFUSE_BASE_URL")
            _client = Langfuse(public_key=public, secret_key=secret, base_url=host, tracer_provider=provider,
                               should_export_span=lambda span: True)  # our own spans too, not only model calls
        from openinference.instrumentation.openai_agents import OpenAIAgentsInstrumentor
        OpenAIAgentsInstrumentor().instrument(tracer_provider=provider)
        import agents
        # coach.py keeps the SDK's own tracing off (its default exporter wants an OpenAI key). The
        # instrumentation has just replaced that exporter with ours, so it is safe to switch on.
        agents.set_tracing_disabled(False)
        _tracer = provider.get_tracer("dont-muck-it")
    except Exception:  # tracing must never stop the app
        log.exception("Could not start tracing: it stays off.")
        _tracer = _client = None
    return _tracer is not None


def shutdown() -> None:
    """Send what is waiting and turn tracing off."""
    global _tracer, _client
    if _tracer:
        from openinference.instrumentation.openai_agents import OpenAIAgentsInstrumentor
        OpenAIAgentsInstrumentor().uninstrument()
        import agents
        agents.set_tracing_disabled(True)
    if _client:
        _client.flush()
    _tracer = _client = None


def flush() -> None:
    if _client:
        _client.flush()


def _clean(attributes: dict) -> dict:
    """OpenTelemetry attributes can't be None, and lists and dicts go in as JSON."""
    return {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in attributes.items() if v is not None}


class Turn:
    """The root span of one coach turn."""

    def __init__(self, span, tags: list[str]):
        self.span, self.tags = span, tags

    def finish(self, first_draft: str, status: str, output: dict) -> None:
        """Called once the turn is over: 'pass', 'block', or 'none' (no model answered)."""
        if self.span:
            self.span.set_attributes(_clean({
                TAGS: [*self.tags, f"first_draft:{first_draft}", f"status:{status}"], OUTPUT: output,
                META + "first_draft": first_draft, META + "status": status}))


@contextmanager
def turn(mode: str, session_id: str | None, hand: int | None, route: str, effort: str | None, input: str):
    """One trace. `mode` is hint, review or question; `route` is the model tried first."""
    if not _tracer:
        yield Turn(None, [])
        return
    tags = [f"mode:{mode}", f"route:{route}", f"effort:{effort or 'default'}"]
    facts = {NAME: f"coach {mode}", SESSION: session_id, TAGS: tags, INPUT: input, META + "mode": mode,
             META + "hand": hand, META + "route": route, META + "effort": effort or "default"}
    with _tracer.start_as_current_span(f"coach {mode}", attributes=_clean(facts)) as span:
        if session_id and _client:  # also put the session on every child span, the way Langfuse expects
            from langfuse import propagate_attributes
            with propagate_attributes(session_id=session_id, tags=tags, trace_name=f"coach {mode}"):
                yield Turn(span, tags)
        else:
            yield Turn(span, tags)


def note(name: str, warning: bool = False, **facts) -> None:
    """A short span inside the current trace: one SQL check or one guard verdict."""
    if _tracer:
        with _tracer.start_as_current_span(name, attributes=_clean({
                **{f"langfuse.observation.metadata.{k}": v for k, v in facts.items()},
                OUTPUT: facts, LEVEL: "WARNING" if warning else "DEFAULT"})):
            pass
