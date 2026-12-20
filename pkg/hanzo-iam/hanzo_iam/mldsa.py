"""ML-DSA-65 as the JOSE signature of every token IAM issues.

Registered form (draft-ietf-cose-dilithium, "ML-DSA for JOSE and COSE"): the JWS
`alg` is "ML-DSA-65"; the signature is pure FIPS 204 ML-DSA-65 over
ASCII(b64url(header) "." b64url(payload)) with the EMPTY context, exactly 3309
bytes; the key is an AKP JWK whose `alg` is "ML-DSA-65" and whose `pub` is the
1952-byte public key, base64url. A token names its key by `kid`; one with no
`kid` is refused rather than tried against every key in the set.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Callable
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PublicKey

ALG = "ML-DSA-65"
KTY = "AKP"
PUBLIC_KEY_BYTES = 1952
SIGNATURE_BYTES = 3309

_B64URL = re.compile(r"[A-Za-z0-9_-]*")


class JwsError(Exception):
    """A token that cannot be read as an ML-DSA-65 JWS. `reason` is one of
    "malformed", "unknown_key" or "bad_signature"."""

    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason = reason


def _decode(segment: str) -> bytes | None:
    if not _B64URL.fullmatch(segment) or len(segment) % 4 == 1:
        return None
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def _json(segment: str) -> dict[str, Any] | None:
    raw = _decode(segment)
    if raw is None:
        return None
    try:
        value = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def header_alg(token: str) -> Any:
    """The `alg` a token's protected header names, or None when unreadable."""
    header = _json(token.split(".", 1)[0])
    return header.get("alg") if header else None


def public_key(jwk: Any) -> MLDSA65PublicKey | None:
    """The verification key of one JWK, or None.

    Only an AKP key whose `alg` is exactly ML-DSA-65, whose `use` is absent or
    "sig", and whose `pub` is 1952 base64url bytes is a key; every other entry
    resolves to no key.
    """
    if not isinstance(jwk, dict) or jwk.get("kty") != KTY or jwk.get("alg") != ALG:
        return None
    if jwk.get("use") not in (None, "", "sig"):
        return None
    pub = jwk.get("pub")
    raw = _decode(pub) if isinstance(pub, str) else None
    if raw is None or len(raw) != PUBLIC_KEY_BYTES:
        return None
    try:
        return MLDSA65PublicKey.from_public_bytes(raw)
    except ValueError:
        return None


def index_keys(document: Any) -> dict[str, list[MLDSA65PublicKey]]:
    """A published JWKS indexed by `kid`; unusable entries are skipped, never fatal."""
    out: dict[str, list[MLDSA65PublicKey]] = {}
    entries = document.get("keys") if isinstance(document, dict) else None
    for entry in entries if isinstance(entries, list) else []:
        key = public_key(entry)
        kid = entry.get("kid") if isinstance(entry, dict) else None
        if key is not None and isinstance(kid, str) and kid:
            out.setdefault(kid, []).append(key)
    return out


def verify(token: str, keys: Callable[[str], list[MLDSA65PublicKey]]) -> dict[str, Any]:
    """Verify a compact JWS signed with ML-DSA-65 and return its payload.

    The header `alg` must be exactly "ML-DSA-65" before any key is read, `kid`
    is required, and the signature must be exactly 3309 bytes. Claims are the
    caller's to check.
    """
    parts = token.split(".")
    if len(parts) != 3:
        raise JwsError("malformed", "not a compact JWS")
    head, body, sig = parts
    header = _json(head)
    if header is None or header.get("alg") != ALG:
        raise JwsError("malformed", "alg is not ML-DSA-65")
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise JwsError("malformed", "token names no key id")
    signature = _decode(sig)
    if signature is None or len(signature) != SIGNATURE_BYTES:
        raise JwsError("bad_signature", "bad signature length")
    payload = _json(body)
    if payload is None:
        raise JwsError("malformed", "payload is not a JSON object")
    candidates = keys(kid)
    if not candidates:
        raise JwsError("unknown_key", f"no key for kid {kid!r}")
    signing_input = f"{head}.{body}".encode("ascii")
    for key in candidates:
        try:
            key.verify(signature, signing_input)
        except InvalidSignature:
            continue
        return payload
    raise JwsError("bad_signature", "signature does not verify")
