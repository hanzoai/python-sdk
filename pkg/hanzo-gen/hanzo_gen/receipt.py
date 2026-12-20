"""The id a serving side gave a model call.

Mirrors ``request_id`` in gen's ``src/embedded/minimal``; ``spec/fixtures/receipt.json`` is the
contract. A run is scored and receipted by the cloud's eval service (``POST /v1/eval/runs``), never here.
"""

from __future__ import annotations

from typing import Any, Mapping


def request_id(headers: list[tuple[str, str]], body: Mapping[str, Any]) -> str | None:
    """The id the serving side gave a model call: ``x-request-id``, ``x-hanzo-request-id``, else the body's ``id``."""
    for target in ("x-request-id", "x-hanzo-request-id"):
        for k, v in headers:
            if k.lower() == target and v.strip():
                return v.strip()
    value = body.get("id")
    return value.strip() if isinstance(value, str) and value.strip() else None
