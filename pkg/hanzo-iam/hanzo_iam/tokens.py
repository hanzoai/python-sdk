"""The ONE place a Hanzo credential is judged valid.

Every auth surface in the SDK answers "am I logged in?" by calling `verify()`
here. It is deliberately the only implementation: the defect this replaces was
`bool(token_string)`, which reported success for the literal string
``fake.not.a.real.jwt`` and made every downstream permission check a lie.

`verify()` fails CLOSED. An unreachable JWKS is not a pass — a client that
cannot check a signature does not know the token is good, and saying otherwise
is the same bug in a new costume. The reason code says which it was so a caller
can tell "your token expired" from "you are offline".
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt

from . import mldsa, routes

# Signature algorithms iam issues: ML-DSA-65, which PyJWT does not know, so it is
# read by `mldsa` — and, until the issuer stops signing anything else, the
# classical algorithms below. `none` is absent by construction — an unsigned
# token is an unauthenticated token, and listing it here is the classic JWT bypass.
ALGORITHMS = ["RS256", "ES256"]

# Reason codes. A caller branches on these; the human string is for the user.
OK = "ok"
NO_CREDENTIAL = "no_credential"
MALFORMED = "malformed"
EXPIRED = "expired"
BAD_SIGNATURE = "bad_signature"
WRONG_ISSUER = "wrong_issuer"
WRONG_AUDIENCE = "wrong_audience"
JWKS_UNREACHABLE = "jwks_unreachable"
UNKNOWN_KEY = "unknown_key"
OPAQUE = "opaque"


@dataclass(frozen=True)
class Verification:
    """The result of judging a credential. Truthy only when genuinely valid."""

    valid: bool
    reason: str
    detail: str = ""
    claims: dict[str, Any] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return self.valid


def _jwks_client(jwks_uri: str) -> jwt.PyJWKClient:
    # PyJWKClient caches signing keys in-process, so a long-lived session pays
    # for the fetch once. Cached per URI so multiple issuers do not collide.
    client = _JWKS_CLIENTS.get(jwks_uri)
    if client is None:
        client = jwt.PyJWKClient(jwks_uri, cache_keys=True, lifespan=600)
        _JWKS_CLIENTS[jwks_uri] = client
    return client


_JWKS_CLIENTS: dict[str, jwt.PyJWKClient] = {}

_KEYS_TTL = 600.0
_KEYS_COOLDOWN = 30.0
_PUBLISHED: dict[str, tuple[float, dict[str, list[Any]]]] = {}


class JwksUnreachable(Exception):
    """The JWKS could not be fetched."""


def _fetch_jwks(jwks_uri: str) -> Any:
    """The JWKS document, or None when the body is not JSON — which is what an
    HTML sign-in page deserialises to and which publishes no key."""
    try:
        response = httpx.get(jwks_uri, headers={"Accept": "application/json"}, timeout=8.0)
        response.raise_for_status()
    except httpx.HTTPError as e:
        raise JwksUnreachable(str(e)) from e
    try:
        return routes.decode(response)
    except routes.IAMError:
        return None


def _keys_of(jwks_uri: str) -> Callable[[str], list[Any]]:
    """The ML-DSA-65 keys a JWKS publishes, by `kid`. Refetched past the TTL, and
    once per cooldown for a `kid` it does not hold (a rotation). A failed refresh
    keeps serving the keys already held; with none held it raises."""

    def keys(kid: str) -> list[Any]:
        held = _PUBLISHED.get(jwks_uri)
        age = time.monotonic() - held[0] if held else float("inf")
        if held is None or age >= _KEYS_TTL or (kid not in held[1] and age >= _KEYS_COOLDOWN):
            try:
                held = (time.monotonic(), mldsa.index_keys(_fetch_jwks(jwks_uri)))
                _PUBLISHED[jwks_uri] = held
            except JwksUnreachable:
                if held is None:
                    raise
        return held[1].get(kid, [])

    return keys


def reset_jwks_cache() -> None:
    """Drop cached signing keys — for tests and for key rotation."""
    _JWKS_CLIENTS.clear()
    _PUBLISHED.clear()


def is_jwt(token: str) -> bool:
    """Report whether `token` is shaped like a JWS compact serialization.

    Shape only. A string that passes this has NOT been verified — that is
    precisely the confusion this module exists to end.
    """
    parts = token.split(".")
    return len(parts) == 3 and all(parts)


def _verify_mldsa(
    token: str, jwks_uri: str, issuer: str | None, audience: str | None, leeway: float
) -> Verification:
    try:
        claims = mldsa.verify(token, _keys_of(jwks_uri))
    except JwksUnreachable as e:
        return Verification(False, JWKS_UNREACHABLE, f"cannot reach {jwks_uri}: {e}")
    except mldsa.JwsError as e:
        return Verification(False, e.reason, str(e))
    now = time.time()
    exp, nbf = claims.get("exp"), claims.get("nbf")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        return Verification(False, MALFORMED, "token has no exp")
    if exp <= now - leeway:
        return Verification(False, EXPIRED, "Signature has expired")
    if nbf is not None and (isinstance(nbf, bool) or not isinstance(nbf, (int, float)) or nbf > now + leeway):
        return Verification(False, MALFORMED, "The token is not yet valid (nbf)")
    if issuer is not None and claims.get("iss") != issuer:
        return Verification(False, WRONG_ISSUER, "Invalid issuer")
    if audience is not None:
        aud = claims.get("aud")
        if audience not in ([aud] if isinstance(aud, str) else aud if isinstance(aud, list) else []):
            return Verification(False, WRONG_AUDIENCE, "Audience doesn't match")
    return Verification(True, OK, claims=claims)


def verify(
    token: str | None,
    *,
    jwks_uri: str,
    issuer: str | None = None,
    audience: str | None = None,
    leeway: float = 30.0,
) -> Verification:
    """Verify `token`'s signature, expiry, issuer and (optionally) audience.

    Args:
        token: The access or ID token to judge. None/empty is not valid.
        jwks_uri: Where the issuer publishes its signing keys. Must be the
            prefixed path — hanzo.id answers 200 text/html on an unmatched
            /.well-known/jwks, which reads as a successful fetch of garbage.
        issuer: Expected `iss`. Checked when given.
        audience: Expected `aud`. Checked when given. Left None by callers that
            hold a token minted for a sibling app and only need to know the
            issuer signed it.
        leeway: Clock-skew tolerance in seconds for time-based claims.

    Returns:
        A Verification. `.valid` is True only if the signature checked out
        against a published key and no claim was violated.
    """
    if not token:
        return Verification(False, NO_CREDENTIAL, "no token present")
    if not is_jwt(token):
        # An opaque credential (an API key) cannot be judged offline. Saying
        # "valid" because it is a non-empty string is the original defect;
        # callers that accept API keys must confirm them against the server.
        return Verification(False, OPAQUE, "credential is not a JWT; verify server-side")

    if mldsa.header_alg(token) == mldsa.ALG:
        return _verify_mldsa(token, jwks_uri, issuer, audience, leeway)

    try:
        signing_key = _jwks_client(jwks_uri).get_signing_key_from_jwt(token)
    except jwt.exceptions.PyJWKClientConnectionError as e:
        return Verification(False, JWKS_UNREACHABLE, f"cannot reach {jwks_uri}: {e}")
    except jwt.exceptions.PyJWKClientError as e:
        # Covers "no key for this kid" and a JWKS document that did not parse —
        # which is what an HTML sign-in page deserialises to.
        return Verification(False, UNKNOWN_KEY, f"no usable signing key from {jwks_uri}: {e}")
    except Exception as e:  # malformed header, unparseable token
        return Verification(False, MALFORMED, str(e))

    try:
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=ALGORITHMS,
            issuer=issuer,
            audience=audience,
            leeway=leeway,
            options={
                "verify_signature": True,
                "verify_exp": True,
                "verify_iss": issuer is not None,
                "verify_aud": audience is not None,
                "require": ["exp"],
            },
        )
    except jwt.ExpiredSignatureError as e:
        return Verification(False, EXPIRED, str(e))
    except jwt.InvalidIssuerError as e:
        return Verification(False, WRONG_ISSUER, str(e))
    except jwt.InvalidAudienceError as e:
        return Verification(False, WRONG_AUDIENCE, str(e))
    except jwt.InvalidSignatureError as e:
        return Verification(False, BAD_SIGNATURE, str(e))
    except jwt.InvalidTokenError as e:
        return Verification(False, MALFORMED, str(e))

    return Verification(True, OK, claims=claims)


def unverified_claims(token: str) -> dict[str, Any]:
    """Decode claims WITHOUT verifying anything — display only.

    Named so that no reader mistakes its output for a trust decision. Use
    `verify()` for anything that gates access.
    """
    return jwt.decode(token, options={"verify_signature": False})
