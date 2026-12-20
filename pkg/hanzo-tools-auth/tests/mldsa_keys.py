"""ML-DSA-65 key and token fixtures. Keys are generated per run; no key, seed or
token is written down anywhere."""

from __future__ import annotations

import base64
import json
from typing import Any

from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _part(value: Any) -> str:
    return b64u(json.dumps(value, separators=(",", ":")).encode())


class Key:
    """A fresh ML-DSA-65 key published under `kid`."""

    def __init__(self, kid: str = "test-key"):
        self.kid = kid
        self.private = MLDSA65PrivateKey.generate()
        self.public = self.private.public_key()

    @property
    def jwk(self) -> dict[str, str]:
        return {
            "kty": "AKP",
            "alg": "ML-DSA-65",
            "use": "sig",
            "kid": self.kid,
            "pub": b64u(self.public.public_bytes_raw()),
        }

    def sign(
        self,
        claims: dict[str, Any],
        header: dict[str, Any] | None = None,
        context: bytes | None = None,
    ) -> str:
        """Sign as IAM does: header {alg, kid, typ}, pure ML-DSA-65, empty context.

        `header` overrides header fields (a None value drops one); `context`
        signs under a non-empty context, which a verifier must refuse.
        """
        head = {"alg": "ML-DSA-65", "kid": self.kid, "typ": "JWT", **(header or {})}
        head = {k: v for k, v in head.items() if v is not None}
        signing = f"{_part(head)}.{_part(claims)}"
        sig = self.private.sign(signing.encode("ascii"), context) if context else self.private.sign(signing.encode("ascii"))
        return f"{signing}.{b64u(sig)}"
