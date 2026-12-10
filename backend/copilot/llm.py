#
# Thin async wrapper around the LLM provider. Everything in the Copilot talks to
# this interface, so tests can swap in a scripted fake (tests/fake_llm.py).
#

import json
import os
import re
from typing import Any, Optional, Protocol

COPILOT_MODEL = os.getenv("COPILOT_MODEL", "gpt-4.1")        # authoring, reviewing, judging
CALLER_MODEL = os.getenv("CALLER_MODEL", "gpt-4.1-mini")     # simulated callers


class LLM(Protocol):
    async def complete_json(self, messages: list[dict], model: Optional[str] = None,
                            temperature: float = 0.2) -> dict: ...

    async def chat(self, messages: list[dict], tools: Optional[list[dict]] = None,
                   model: Optional[str] = None, temperature: float = 0.7) -> dict:
        """Returns {"content": str | None, "tool_calls": [{"id", "name", "arguments": dict}]}"""
        ...


def parse_json(text: str) -> dict:
    """Parse a JSON object, tolerating ```json fences or prose around it."""
    text = (text or "").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        return json.loads(m.group(1))
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        return json.loads(text[start:end + 1])
    raise ValueError("Model did not return JSON")


class OpenAILLM:
    def __init__(self, api_key: Optional[str] = None):
        from openai import AsyncOpenAI

        self.client = AsyncOpenAI(api_key=api_key or os.environ.get("OPENAI_API_KEY"))

    async def complete_json(self, messages, model=None, temperature=0.2) -> dict:
        resp = await self.client.chat.completions.create(
            model=model or COPILOT_MODEL,
            messages=messages,
            temperature=temperature,
            response_format={"type": "json_object"},
        )
        return parse_json(resp.choices[0].message.content or "")

    async def chat(self, messages, tools=None, model=None, temperature=0.7) -> dict:
        kwargs: dict[str, Any] = {}
        if tools:
            kwargs["tools"] = tools
        resp = await self.client.chat.completions.create(
            model=model or COPILOT_MODEL, messages=messages, temperature=temperature, **kwargs
        )
        msg = resp.choices[0].message
        calls = []
        for tc in msg.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append({"id": tc.id, "name": tc.function.name, "arguments": args})
        return {"content": msg.content, "tool_calls": calls}
