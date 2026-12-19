"""The learning identity gate: base-model and tokenizer digests must be real file digests.

Mirrors ``verify_real_identity_digests`` in ``src/learning/verify.rs``;
``spec/fixtures/identity.json`` is the contract.
"""

from __future__ import annotations

import string
import hashlib


def is_valid_sha256_hex(s: str) -> bool:
    return len(s) == 64 and all(c in string.hexdigits for c in s) and not all(c == "0" for c in s)


def is_synthetic_model_digest(digest: str, model: str) -> bool:
    """A digest of the model's name rather than of its files."""
    lower = digest.lower()
    inputs = (f"hanzo:base-model:{model}:v1", f"hanzo:tokenizer:{model}:v1", f"base-model:{model}", f"tokenizer:{model}", model, f"{model}:base", f"{model}:tokenizer")
    return any(hashlib.sha256(s.encode("utf-8")).hexdigest() == lower for s in inputs)


def verify_real_identity_digests(base_model_sha256: str | None, tokenizer_sha256: str | None, model: str) -> None:
    """Raise unless both digests are present, valid, not name-derived, and distinct."""
    if base_model_sha256 is None:
        raise ValueError("missing verified base_model_sha256 — refusing learned-weight compatibility check")
    if tokenizer_sha256 is None:
        raise ValueError("missing verified tokenizer_sha256 — refusing learned-weight compatibility check")
    for label, digest in (("base_model_sha256", base_model_sha256), ("tokenizer_sha256", tokenizer_sha256)):
        if not is_valid_sha256_hex(digest) or is_synthetic_model_digest(digest, model):
            raise ValueError(f"{label} `{digest}` is invalid or synthetic (model-name derived)")
    if base_model_sha256.lower() == tokenizer_sha256.lower():
        raise ValueError("base_model_sha256 and tokenizer_sha256 must be distinct verified file digests")


def pin(identity: dict, expected_sha256: str, requested_model: str | None = None) -> dict[str, str]:
    """The pin a run holds an engine to (``learning::engine_identity::pin``): the engine must serve
    exactly ``expected_sha256``, name a build, and be serving the model asked for. Never an alias, never another loaded model."""
    if not is_valid_sha256_hex(expected_sha256):
        raise ValueError(f"the pinned checkpoint `{expected_sha256}` is not a 64-hex SHA-256")
    verify_real_identity_digests(identity.get("base_model_sha256"), identity.get("tokenizer_sha256"), identity["model_id"])
    actual = identity["base_model_sha256"]
    if actual.lower() != expected_sha256.lower():
        raise ValueError("checkpoint mismatch: the engine serves a different checkpoint than the run is pinned to")
    if requested_model and requested_model.strip():
        if requested_model != identity["model_id"]:
            raise ValueError(f"model `{requested_model}` was asked for but the engine reports `{identity['model_id']}`; an alias or another loaded model is never substituted")
    version, rev = (identity.get("engine_version") or "").strip(), (identity.get("git_rev") or "").strip()
    if not version or not rev:
        raise ValueError("engine reports no build (engine_version and git_rev are both required)")
    return {"model_id": identity["model_id"], "base_model_sha256": actual.lower(), "build": f"{version}@{rev}"}
