"""Hashes and chains of ``hanzo-run-receipt/v1``; mirrors ``src/receipt/{hash,build}.rs``.

``canon`` is canonical JSON (keys sorted, no whitespace), ``H`` is SHA-256. Every tag is followed
by a NUL byte and a 64-hex digest enters a hash as its 32 bytes. Hashed objects hold no floats.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canon(v: Any) -> str:
    return json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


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


def prompt_hash(nonce: Any, run_prompt_sha256: Any) -> str | None:
    """The A-Chain ``PromptHash`` of one request: ``H("hanzo/attest/prompt/v1" 0 nonce run_prompt_sha256)``. The nonce is
    the request's own, registered in the design; ``run_prompt_sha256`` is the engine's ``usage.run.prompt_sha256``."""
    parts = [unhex(nonce), unhex(run_prompt_sha256)]
    return None if any(p is None for p in parts) else _tagged("hanzo/attest/prompt/v1", *parts)  # type: ignore[arg-type]


def output_hash(completion_sha256: Any, run_output_sha256: Any) -> str | None:
    """The A-Chain ``CanonicalOutputHash``: ``H("hanzo/attest/output/v1" 0 completion_sha256 run_output_sha256)``."""
    parts = [unhex(completion_sha256), unhex(run_output_sha256)]
    return None if any(p is None for p in parts) else _tagged("hanzo/attest/output/v1", *parts)  # type: ignore[arg-type]


def list_sha256(items: list[tuple[str, str]]) -> str:
    return canon_sha256([{"id": i, "input_sha256": h} for i, h in sorted(items)])


def float_at(v: Any, at: str = "$") -> str | None:
    if isinstance(v, float):
        return at
    if isinstance(v, list):
        return next((p for i, x in enumerate(v) if (p := float_at(x, f"{at}[{i}]"))), None)
    if isinstance(v, dict):
        return next((p for k, x in v.items() if (p := float_at(x, f"{at}.{k}"))), None)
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
