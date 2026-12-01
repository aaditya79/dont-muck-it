"""A stand-in for Gemini that plays back a script, so coach tests cost nothing.

Each step is one model turn:
    "SELECT ..."        -> the model calls run_sql with that query
    {...}               -> the model gives its final answer (the Advice fields)

It also records what it was shown and the reasoning effort it was asked for.
    SomeException(...)  -> the provider fails on that call
"""

import json

from agents import ModelResponse, Usage
from agents.models.interface import Model
from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage, ResponseOutputText


class ScriptedModel(Model):
    def __init__(self, steps: list):
        self.steps = list(steps)
        self.calls: list[dict] = []  # what the model was shown on each turn

    async def get_response(self, system_instructions, input, model_settings, *args, **kwargs) -> ModelResponse:
        effort = model_settings.reasoning.effort if model_settings.reasoning else None
        self.calls.append({"system": system_instructions, "input": json.dumps(input, default=str), "effort": effort})
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        n = len(self.calls)
        if isinstance(step, str):
            item = ResponseFunctionToolCall(
                id=f"fc{n}", call_id=f"call{n}", name="run_sql", type="function_call",
                arguments=json.dumps({"sql": step}),
            )
        else:
            text = ResponseOutputText(text=json.dumps(step), type="output_text", annotations=[])
            item = ResponseOutputMessage(id=f"msg{n}", role="assistant", status="completed",
                                         type="message", content=[text])
        return ModelResponse(output=[item], usage=Usage(), response_id=None)

    def stream_response(self, *args, **kwargs):
        raise NotImplementedError
