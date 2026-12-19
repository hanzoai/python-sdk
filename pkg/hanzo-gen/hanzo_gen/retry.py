"""Which model-endpoint responses are worth sending again.

Mirrors ``judge_response`` and its helpers in ``src/embedded/minimal/store.rs``;
``spec/fixtures/retry.json`` is the contract.
"""

from __future__ import annotations

import re
import json
from typing import Any, Sequence
from dataclasses import dataclass

from .sse import SseError, reassemble

BACKOFFS_MS: tuple[int, ...] = (500, 1_000, 2_000, 4_000)

_U16 = re.compile(r"\+?[0-9]+")


def is_retryable_status(code: int) -> bool:
    """A transient upstream fault; never 400/401/403/404."""
    return code in (429, 500, 502, 503, 504)


def _loads(text: str) -> Any:
    def reject(name: str) -> Any:
        raise ValueError(name)

    return json.loads(text, parse_constant=reject)


def _status(value: Any) -> int | None:
    if type(value) is int:
        return value if 0 <= value <= 0xFFFF else None
    if isinstance(value, str) and _U16.fullmatch(value):
        n = int(value)
        return n if n <= 0xFFFF else None
    return None


def embedded_failure(body: str) -> int | None:
    """The status a proxy hid inside a 200 envelope, only when nothing billable came back."""
    try:
        v = _loads(body)
    except ValueError:
        return None
    if not isinstance(v, dict):
        return None
    choices = v.get("choices")
    if (
        v.get("usage") is not None
        or (choices is not None and (not isinstance(choices, list) or len(choices) > 0))
        or "output" in v
    ):
        return None
    err = v.get("error")
    if err is None and not isinstance(v.get("detail"), str):
        return None
    inner = err if isinstance(err, dict) else {}
    for code in (v.get("status"), inner.get("status"), inner.get("code")):
        status = _status(code)
        if status is not None and 400 <= status <= 599:
            return status
    return None


def is_malformed_json_body(code: int, body: str) -> bool:
    """A 2xx whose body is empty or not JSON (a proxy cut, an HTML error page)."""
    if not 200 <= code < 300:
        return False
    trimmed = body.strip()
    if not trimmed:
        return True
    try:
        _loads(trimmed)
    except ValueError:
        return True
    return False


def is_sse_response(headers: Sequence[tuple[str, str]], body: str) -> bool:
    return any(k.lower() == "content-type" and "text/event-stream" in v.lower() for k, v in headers) or body.lstrip().startswith(
        "data:"
    )


@dataclass(frozen=True)
class Judged:
    """``transient``: send again if backoff remains. ``reply``: ``(code, body)`` otherwise, or ``None`` with ``error``."""

    transient: bool
    reply: tuple[int, str] | None
    error: str | None = None


def judge(code: int, headers: Sequence[tuple[str, str]], text: str) -> Judged:
    ok = 200 <= code < 300
    sse = ok and is_sse_response(headers, text)
    if ok and not sse:
        code = embedded_failure(text) or code
    if is_retryable_status(code):
        return Judged(True, (code, text))
    if sse:
        try:
            body = json.dumps(reassemble(text), separators=(",", ":"), sort_keys=True)
        except SseError as err:
            return Judged(True, None, str(err))
        return Judged(False, (code, body))
    return Judged(is_malformed_json_body(code, text), (code, text))
