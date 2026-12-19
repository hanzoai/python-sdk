"""Reassemble an OpenAI chat-completions SSE stream into one chat completion.

Mirrors ``reassemble_sse_chat_completion`` in ``src/embedded/minimal/store.rs``;
``spec/fixtures/sse.json`` is the contract.
"""

from __future__ import annotations

import json
from typing import Any


class SseError(ValueError):
    """The stream is empty, truncated, or carries a chunk that is not JSON."""


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _index(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def reassemble(sse: str) -> dict[str, Any]:
    ident = ""
    model = ""
    finish_reason: str | None = None
    content = ""
    calls: dict[int, dict[str, str]] = {}
    usage: dict[str, Any] | None = None
    chunks = 0
    done = False

    for raw in sse.split("\n"):
        line = raw.rstrip("\r").strip()
        if not line or line.startswith(":"):
            continue
        if not line.startswith("data:"):
            continue
        data = line[len("data:") :].strip()
        if not data:
            continue
        if data == "[DONE]":
            done = True
            break
        try:
            chunk = json.loads(data, parse_constant=_reject)
        except ValueError as err:
            raise SseError("decoding SSE chat completion chunk JSON") from err
        chunks += 1
        if not isinstance(chunk, dict):
            continue

        if not ident and (s := _str(chunk.get("id"))) is not None:
            ident = s
        if (s := _str(chunk.get("model"))):
            model = s
        if isinstance(chunk.get("usage"), dict):
            usage = chunk["usage"]

        choices = chunk.get("choices")
        choice = choices[0] if isinstance(choices, list) and choices else None
        if not isinstance(choice, dict):
            continue
        if (s := _str(choice.get("finish_reason"))) is not None:
            finish_reason = s
        delta = choice.get("delta")
        message = choice.get("message")
        if isinstance(delta, dict):
            if (s := _str(delta.get("content"))) is not None:
                content += s
            tcs = delta.get("tool_calls")
            for pos, tc in enumerate(tcs if isinstance(tcs, list) else []):
                tc = tc if isinstance(tc, dict) else {}
                idx = _index(tc.get("index"))
                acc = calls.setdefault(pos if idx is None else idx, {"id": "", "kind": "", "name": "", "arguments": ""})
                if s := _str(tc.get("id")):
                    acc["id"] = s
                if s := _str(tc.get("type")):
                    acc["kind"] = s
                fn = tc.get("function")
                if isinstance(fn, dict):
                    acc["name"] += _str(fn.get("name")) or ""
                    acc["arguments"] += _str(fn.get("arguments")) or ""
        elif isinstance(message, dict):
            if (s := _str(message.get("content"))) is not None:
                content += s
            tcs = message.get("tool_calls")
            for pos, tc in enumerate(tcs if isinstance(tcs, list) else []):
                tc = tc if isinstance(tc, dict) else {}
                acc = calls.setdefault(pos, {"id": "", "kind": "", "name": "", "arguments": ""})
                if (s := _str(tc.get("id"))) is not None:
                    acc["id"] = s
                if (s := _str(tc.get("type"))) is not None:
                    acc["kind"] = s
                fn = tc.get("function")
                if isinstance(fn, dict):
                    if (s := _str(fn.get("name"))) is not None:
                        acc["name"] = s
                    if (s := _str(fn.get("arguments"))) is not None:
                        acc["arguments"] = s

    if chunks == 0:
        raise SseError("empty SSE chat completion stream (0 data chunks)")
    if not done and finish_reason is None:
        raise SseError("truncated SSE chat completion stream (missing finish_reason and [DONE])")

    message_out: dict[str, Any] = {"role": "assistant"}
    message_out["content"] = None if not content and calls else content
    if calls:
        message_out["tool_calls"] = [
            {
                "id": acc["id"] or f"call_{idx}",
                "type": acc["kind"] or "function",
                "function": {"name": acc["name"], "arguments": acc["arguments"]},
            }
            for idx, acc in sorted(calls.items())
        ]
    out: dict[str, Any] = {}
    if ident:
        out["id"] = ident
    out["object"] = "chat.completion"
    if model:
        out["model"] = model
    out["choices"] = [{"index": 0, "message": message_out, "finish_reason": finish_reason or "stop"}]
    if usage is not None:
        out["usage"] = usage
    return out


def _reject(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")
