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

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt

from . import mldsa, routes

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


_KEYS_TTL = 600.0
_KEYS_FLOOR = 10.0
_KEYS_STALE = max(4 * _KEYS_TTL, 3600.0)


@dataclass
class _Held:
    good: float  # when the last fetch that answered was made
    keys: dict[str, list[Any]]


_PUBLISHED: dict[str, _Held] = {}
_TRIED: dict[str, float] = {}  # when the endpoint was last asked, answered or not
_FETCHING = threading.Lock()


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
    """The ML-DSA-65 keys a JWKS publishes, by `kid`. Refetched past the TTL and
    for a `kid` it does not hold (a rotation), never more than once per floor
    and one caller at a time; the set an answer publishes replaces the one
    held. A refetch that fails keeps the keys held only until they are older
    than the stale bound; with none held it raises."""

    def keys(kid: str) -> list[Any]:
        if not kid:
            return []
        with _FETCHING:
            now = time.monotonic()
            held = _PUBLISHED.get(jwks_uri)
            if held is not None and now - held.good > _KEYS_STALE:
                del _PUBLISHED[jwks_uri]
                held = None
            tried = _TRIED.get(jwks_uri)
            due = held is None or now - held.good >= _KEYS_TTL or kid not in held.keys
            failure: JwksUnreachable | None = None
            if due and (tried is None or now - tried >= _KEYS_FLOOR):
                _TRIED[jwks_uri] = now
                try:
                    held = _Held(now, mldsa.index_keys(_fetch_jwks(jwks_uri)))
                    _PUBLISHED[jwks_uri] = held
                except JwksUnreachable as e:
                    failure = e
            if held is None:
                raise failure or JwksUnreachable("the keys were asked for less than 10 seconds ago")
            return held.keys.get(kid, [])

    return keys


def reset_jwks_cache() -> None:
    """Drop cached signing keys — for tests and for key rotation."""
    _PUBLISHED.clear()
    _TRIED.clear()


def is_jwt(token: str) -> bool:
    """Report whether `token` is shaped like a JWS compact serialization.

    Shape only. A string that passes this has NOT been verified — that is
    precisely the confusion this module exists to end.
    """
    parts = token.split(".")
    return len(parts) == 3 and all(parts)


def _check(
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

    return _check(token, jwks_uri, issuer, audience, leeway)


def require(
    token: str | None,
    *,
    jwks_uri: str,
    issuer: str | None = None,
    audience: str | None = None,
    leeway: float = 30.0,
) -> dict[str, Any]:
    """The claims of a valid token. Anything else raises: `jwt.ExpiredSignatureError`
    for an expired one, `jwt.InvalidTokenError` for the rest."""
    result = verify(token, jwks_uri=jwks_uri, issuer=issuer, audience=audience, leeway=leeway)
    if result.valid:
        return result.claims
    if result.reason == EXPIRED:
        raise jwt.ExpiredSignatureError(result.detail)
    raise jwt.InvalidTokenError(f"{result.reason}: {result.detail}")


def unverified_claims(token: str) -> dict[str, Any]:
    """Decode claims WITHOUT verifying anything — display only.

    Named so that no reader mistakes its output for a trust decision. Use
    `verify()` for anything that gates access.
    """
    return jwt.decode(token, options={"verify_signature": False})
