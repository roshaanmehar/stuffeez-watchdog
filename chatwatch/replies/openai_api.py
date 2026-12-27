"""OpenAI's Responses API, as thin as it can be.

``respond`` sends one request (and, when the model asks for a tool, the
follow-ups with the tool's answer), returns the parsed JSON the schema asked
for, and adds up the tokens so the caller can say what it cost. Requests are
sent with ``store: false``: OpenAI keeps nothing for later, so reasoning is
carried between tool rounds as encrypted content instead. An error says the
status and OpenAI's error code, never anything from the chat.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Callable

import httpx

log = logging.getLogger("chatwatch.replies.openai")

URL = "https://api.openai.com/v1/responses"


class OpenAIError(RuntimeError):
    pass


@dataclass
class Usage:
    tokens_in: int = 0
    tokens_cached: int = 0
    tokens_out: int = 0

    def add(self, u: dict[str, Any] | None) -> None:
        u = u or {}
        self.tokens_in += int(u.get("input_tokens") or 0)
        self.tokens_cached += int((u.get("input_tokens_details") or {}).get("cached_tokens") or 0)
        self.tokens_out += int(u.get("output_tokens") or 0)


def respond(
    client: httpx.Client,
    key: str,
    model: str,
    instructions: str,
    text: str,
    schema: dict[str, Any],
    usage: Usage,
    tools: list[dict[str, Any]] | None = None,
    on_tool: Callable[[str, dict[str, Any]], Any] | None = None,
    effort: str = "low",
    max_rounds: int = 4,
) -> dict[str, Any]:
    if not key:
        raise OpenAIError("OPENAI_API_KEY is not set")
    items: list[dict[str, Any]] = [{"role": "user", "content": text}]
    for _ in range(max_rounds):
        body: dict[str, Any] = {
            "model": model,
            "instructions": instructions,
            "input": items,
            "store": False,
            "include": ["reasoning.encrypted_content"],
            "reasoning": {"effort": effort},
            "text": {"format": {"type": "json_schema", "name": schema["title"], "schema": schema["schema"], "strict": True}},
        }
        if tools:
            body["tools"] = tools
        try:
            r = client.post(URL, json=body, headers={"Authorization": f"Bearer {key}"}, timeout=45)
        except httpx.HTTPError as exc:
            raise OpenAIError(f"no answer from OpenAI ({type(exc).__name__})")
        if r.status_code != 200:
            try:
                err = r.json().get("error") or {}
            except ValueError:
                err = {}
            raise OpenAIError(f"OpenAI HTTP {r.status_code}: {err.get('code') or err.get('type') or 'error'}")
        data = r.json()
        usage.add(data.get("usage"))
        output = data.get("output") or []
        calls = [o for o in output if o.get("type") == "function_call"]
        if calls and on_tool:
            items.extend(output)
            for c in calls:
                try:
                    args = json.loads(c.get("arguments") or "{}")
                except ValueError:
                    args = {}
                try:
                    result = on_tool(c.get("name") or "", args)
                except Exception as exc:  # noqa: BLE001 — the model is told the lookup failed
                    log.warning("tool %s failed: %s", c.get("name"), type(exc).__name__)
                    result = {"error": "The lookup failed. Do not guess; hand over if you need it."}
                items.append({"type": "function_call_output", "call_id": c.get("call_id"), "output": json.dumps(result)})
            continue
        words = "".join(
            part.get("text") or ""
            for o in output if o.get("type") == "message"
            for part in o.get("content") or [] if part.get("type") == "output_text"
        )
        try:
            return json.loads(words)
        except ValueError:
            raise OpenAIError("OpenAI's answer was not the JSON asked for")
    raise OpenAIError("OpenAI kept asking for lookups")
