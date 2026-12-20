"""Hashes and chains of ``hanzo-run-receipt/v1``; mirrors ``src/receipt/{hash,build}.rs``.

``canon`` is canonical JSON (keys sorted, no whitespace, numbers as RFC 8785 writes them), ``H`` is SHA-256.
Every tag is followed by a NUL byte and a 64-hex digest enters a hash as its 32 bytes. A hashed object holds
no float except under an arm's ``config.request``, the body its requests are made of.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Any, Iterable


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _number(v: int | float) -> str:
    """An integer in ``[-2**63, 2**64)`` in full; any other number as ECMAScript writes it (RFC 8785 3.2.2.3): the
    shortest digits that read back to the same double, in plain decimal for a decimal exponent from -6 to 21 and in
    exponent form outside it, and zero, ``-0`` too, as ``0``."""
    if isinstance(v, int) and -(1 << 63) <= v < 1 << 64:
        return str(v)
    f = float(v)
    if f != f or f in (float("inf"), float("-inf")):
        raise ValueError("a number JSON cannot write")
    if f == 0:
        return "0"
    t = Decimal(repr(abs(f))).as_tuple()
    digits = "".join(map(str, t.digits))
    kept = digits.rstrip("0")
    exp = int(t.exponent) + len(digits) - len(kept)
    k, n = len(kept), len(kept) + exp
    sign = "-" if f < 0 else ""
    if k <= n <= 21:
        return sign + kept + "0" * (n - k)
    if 0 < n <= 21:
        return sign + kept[:n] + "." + kept[n:]
    if -6 < n <= 0:
        return sign + "0." + "0" * -n + kept
    e = n - 1
    return sign + kept[0] + ("." + kept[1:] if k > 1 else "") + "e" + ("-" if e < 0 else "+") + str(abs(e))


def canon(v: Any) -> str:
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, (int, float)):
        return _number(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, (list, tuple)):
        return "[" + ",".join(canon(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + canon(v[k]) for k in sorted(v)) + "}"
    raise TypeError(f"{type(v).__name__} is not JSON")


def canon_sha256(v: Any) -> str:
    return sha256(canon(v).encode())


def unhex(s: Any) -> bytes | None:
    if not isinstance(s, str) or len(s) != 64 or any(c not in "0123456789abcdef" for c in s):
        return None
    return bytes.fromhex(s)


def _tagged(tag: str, *parts: bytes) -> str:
    return sha256(tag.encode() + b"\x00" + b"".join(parts))


def without(v: Any, keys: Iterable[str]) -> Any:
    keys = set(keys)
    return {k: x for k, x in v.items() if k not in keys} if isinstance(v, dict) else v


def genesis(design_hash: str, base: str | None, binary: str) -> str | None:
    """A run that measured no checkpoint (``base`` null or empty) enters 32 zero bytes in its place."""
    parts = [unhex(design_hash), bytes(32) if not base else unhex(base), unhex(binary)]
    return None if any(p is None for p in parts) else _tagged("hanzo-sample-genesis-v1", *parts)  # type: ignore[arg-type]


def sample_link(prev: str, sample: dict[str, Any]) -> str | None:
    p = unhex(prev)
    return None if p is None else _tagged("hanzo-sample-v1", p, canon(without(sample, ["prev_sha256", "sample_sha256"])).encode())


def receipt_hash(receipt: dict[str, Any]) -> str:
    r = {**receipt, "chain": without(receipt.get("chain", {}), ["receipt_sha256"])}
    return _tagged("hanzo-receipt-v1", canon(r).encode())


def prompt_hash(nonce: Any, input_ids: Any, item: Any, request: Any) -> str | None:
    """The A-Chain ``PromptHash`` of one request: ``H("hanzo/attest/prompt/v1" 0 nonce input_ids item request)``. The nonce
    is the request's own (``nonce_of``); ``input_ids`` is the engine's ``usage.run.input_ids_sha256`` for the call, ``item``
    and ``request`` are hanzod's ``item_sha256`` and ``request_sha256`` of the body it received, which the verifier derives
    from the registered item input and the request the registered arm sends (``request_digest`` of its ``config.request``)."""
    parts = [unhex(nonce), unhex(input_ids), unhex(item), unhex(request)]
    return None if any(p is None for p in parts) else _tagged("hanzo/attest/prompt/v1", *parts)  # type: ignore[arg-type]


def nonce_of(core: Any, arm: str, item: str, repeat: int) -> str | None:
    """``H("hanzo/attest/nonce/v1" 0 core canon([arm, item, repeat]))``: a nonce belongs to one design and one request."""
    c = unhex(core)
    return None if c is None else _tagged("hanzo/attest/nonce/v1", c, canon([arm, item, repeat]).encode())


def design_core_sha256(design: dict[str, Any]) -> str:
    """``H(canon(design without requests))``: what the nonces of a design's requests are derived from."""
    return canon_sha256(without(design, ["requests"]))


def item_sha256(body: dict[str, Any]) -> str | None:
    """The item digest of a chat request body: the SHA-256 of the content of its last message."""
    msgs = body.get("messages") if isinstance(body, dict) else None
    if not isinstance(msgs, list) or not msgs:
        return None
    content = msgs[-1].get("content") if isinstance(msgs[-1], dict) else None
    return sha256(content.encode()) if isinstance(content, str) else canon_sha256(content)


def request_digest(request: dict[str, Any]) -> str:
    """The request digest of what an arm sends before the item: ``H("hanzo/attest/request/v1" 0 canon(request without
    stream, stream_options and user))``. An arm registers the request itself, in ``config.request``, and the verifier
    derives this digest from it."""
    return _tagged("hanzo/attest/request/v1", canon(without(request, ["stream", "stream_options", "user"])).encode())


def request_sha256(body: dict[str, Any]) -> str | None:
    """The request digest of a chat request body: that of the body without its last message, the item."""
    msgs = body.get("messages") if isinstance(body, dict) else None
    if not isinstance(msgs, list) or not msgs:
        return None
    return request_digest({**body, "messages": msgs[:-1]})


def output_hash(completion_sha256: Any, output_ids: Any) -> str | None:
    """The A-Chain ``CanonicalOutputHash``: ``H("hanzo/attest/output/v1" 0 completion_sha256 output_ids_sha256)``."""
    parts = [unhex(completion_sha256), unhex(output_ids)]
    return None if any(p is None for p in parts) else _tagged("hanzo/attest/output/v1", *parts)  # type: ignore[arg-type]


def list_sha256(items: list[tuple[str, str]]) -> str:
    return canon_sha256([{"id": i, "input_sha256": h} for i, h in sorted(items)])


def float_at(v: Any, at: str = "$") -> str | None:
    """The path of the first float anywhere in ``v``, except in the request an arm's ``config`` holds. An integer
    outside ``[-2**63, 2**64)`` is one: a reader without arbitrary-precision integers reads it as a float."""
    if isinstance(v, float) or (isinstance(v, int) and not isinstance(v, bool) and not -(1 << 63) <= v < 1 << 64):
        return at
    if isinstance(v, list):
        return next((p for i, x in enumerate(v) if (p := float_at(x, f"{at}[{i}]"))), None)
    if isinstance(v, dict):
        return next((p for k, x in v.items() if not f"{at}.{k}".endswith(".config.request") and (p := float_at(x, f"{at}.{k}"))), None)
    return None


def finish(receipt: dict[str, Any]) -> None:
    """Derive every hash of a receipt from what it holds: ``build::finish``."""
    design_hash = canon_sha256(receipt["claim"]["design"])
    receipt["claim"]["design_hash"] = design_hash
    for a in receipt["arms"]:
        a["config_hash"] = canon_sha256(a["config"])
    gen = genesis(design_hash, receipt["engine"]["base_model_sha256"], receipt["harness"]["binary_sha256"])
    if gen is None:
        raise ValueError("a digest of the genesis is not 64 hex")
    receipt["chain"]["genesis_sha256"] = gen
    prev = gen
    for s in receipt["samples"]:
        s["prev_sha256"] = prev
        s["sample_sha256"] = prev = sample_link(prev, s) or ""
    receipt["chain"]["samples_head_sha256"] = prev
    receipt["chain"]["receipt_sha256"] = receipt_hash(receipt)
