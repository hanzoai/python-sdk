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
