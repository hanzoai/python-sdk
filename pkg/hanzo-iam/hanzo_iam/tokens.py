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

import asyncio
import json
import threading
import time
import weakref
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt

from . import mldsa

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


_KEYS_TTL = 600.0
_KEYS_FLOOR = 10.0
_KEYS_STALE = max(4 * _KEYS_TTL, 3600.0)
_FETCH_DEADLINE = 10.0  # the whole read of a key set, connect to last byte
_FETCH_MAX_BYTES = 1024 * 1024


class JwksUnreachable(Exception):
    """The JWKS could not be fetched."""


class _Flight:
    """A key-set read in progress. A caller that needs the answer waits on `done`;
    no lock is held while it does, so a slow endpoint holds up the callers that
    need it and nobody else."""

    def __init__(self) -> None:
        self.done = threading.Event()
        self.failure: Exception | None = None

    def wait(self) -> None:
        # The read is bounded by _FETCH_DEADLINE on its own; the margin only keeps
        # a defect there from holding a caller for good.
        self.done.wait(_FETCH_DEADLINE + 2.0)


def _get(jwks_uri: str) -> Any:
    """One read of the key set: no redirect is followed, the status is 200, the
    body is at most 1 MiB (the read stops and the connection is dropped at the
    first byte past it) and the last byte arrives within the deadline. The body
    is the document, or None when it is not JSON — which is what an HTML sign-in
    page deserialises to and which publishes no key."""
    deadline = time.monotonic() + _FETCH_DEADLINE
    body = bytearray()
    try:
        with (
            httpx.Client(follow_redirects=False, timeout=_FETCH_DEADLINE) as client,
            client.stream("GET", jwks_uri, headers={"Accept": "application/json"}) as response,
        ):
            if response.status_code != 200:
                raise JwksUnreachable(f"{jwks_uri} answered {response.status_code}")
            declared = response.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > _FETCH_MAX_BYTES:
                raise JwksUnreachable(f"{jwks_uri} announced more than {_FETCH_MAX_BYTES} bytes")
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > _FETCH_MAX_BYTES:
                    raise JwksUnreachable(f"{jwks_uri} answered with more than {_FETCH_MAX_BYTES} bytes")
                if time.monotonic() > deadline:
                    raise JwksUnreachable(f"{jwks_uri} did not finish answering in {_FETCH_DEADLINE:g} s")
            kind = response.headers.get("content-type", "")
    except httpx.HTTPError as e:
        raise JwksUnreachable(str(e)) from e
    if "json" not in kind:
        return None
    try:
        return json.loads(bytes(body))
    except ValueError:
        return None


def _fetch_jwks(jwks_uri: str) -> Any:
    """The JWKS document, or None when the body is not JSON. The whole read, name
    lookup included, gets _FETCH_DEADLINE seconds: past it the caller stops
    waiting, whatever the read is doing."""
    outcome: list[tuple[bool, Any]] = []

    def read() -> None:
        try:
            outcome.append((True, _get(jwks_uri)))
        except Exception as e:  # handed to the caller below
            outcome.append((False, e))

    worker = threading.Thread(target=read, daemon=True)
    worker.start()
    worker.join(_FETCH_DEADLINE)
    if not outcome:
        raise JwksUnreachable(f"{jwks_uri} did not answer in {_FETCH_DEADLINE:g} s")
    ok, value = outcome[0]
    if ok:
        return value
    raise value


_GATES: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()


def _gate() -> asyncio.Lock:
    """The lock one event loop's callers queue on before a verification that
    needs the endpoint asked; a lock is bound to the loop that first waits on it."""
    loop = asyncio.get_running_loop()
    gate = _GATES.get(loop)
    if gate is None:
        gate = _GATES[loop] = asyncio.Lock()
    return gate


class JwkClient(jwt.PyJWKClient):
    """PyJWKClient that holds the key set itself: refetched past the TTL and for
    a `kid` it does not hold, never more than once per floor and by one caller
    at a time, the others waiting on that read outside any lock. A set an answer
    publishes replaces the one held; a refetch that fails, or answers with no
    usable key, keeps it only until it is older than the stale bound. The read
    is bounded like every key fetch: a redirect is a failure, the body is at
    most 1 MiB and the whole of it must arrive within 10 seconds."""

    def __init__(self, uri: str):
        super().__init__(uri, cache_jwk_set=False, timeout=_FETCH_DEADLINE)
        self._set: jwt.PyJWKSet | None = None
        self._good = 0.0  # when the last fetch that answered was made
        self._asked: float | None = None  # when the endpoint was last asked, answered or not
        self._flight: _Flight | None = None
        self._one = threading.Lock()  # guards the four above; never held while the network is waited on

    def fetch_data(self) -> Any:
        """The key set document, read under the bounds above."""
        try:
            document = _fetch_jwks(self.uri)
        except JwksUnreachable as e:
            raise jwt.exceptions.PyJWKClientConnectionError(str(e)) from e
        if not isinstance(document, dict):
            raise jwt.exceptions.PyJWKClientError(f"{self.uri} did not answer with a JSON object")
        return document

    def held(self, token: str):
        """The signing key `token` names, when the set held is inside its TTL and
        has it; otherwise None. It never asks the network and takes no lock, so
        it answers while another caller's fetch is in flight."""
        keys, good = self._set, self._good
        if keys is None or time.monotonic() - good >= _KEYS_TTL:
            return None
        try:
            kid = jwt.get_unverified_header(token).get("kid")
        except jwt.InvalidTokenError:
            return None
        if not kid:
            return None
        return next((k for k in keys.keys if k.key_id == kid and k.public_key_use in ("sig", None)), None)

    async def get_signing_key_from_jwt_async(self, token: str):
        """`get_signing_key_from_jwt` without blocking the event loop. A key held
        answers in the loop; one that needs the endpoint asked waits its turn and
        runs in a single worker thread, so a flood of unknown key ids holds one
        thread, not the pool."""
        key = self.held(token)
        if key is not None:
            return key
        async with _gate():
            key = self.held(token)
            if key is not None:
                return key
            return await asyncio.to_thread(self.get_signing_key_from_jwt, token)

    def get_jwk_set(self, refresh: bool = False):
        lead = False
        with self._one:
            now = time.monotonic()
            if self._set is not None and now - self._good > _KEYS_STALE:
                self._set = None
            due = self._set is None or refresh or now - self._good >= _KEYS_TTL
            flight = self._flight if due else None
            if due and flight is None and (self._asked is None or now - self._asked >= _KEYS_FLOOR):
                self._asked = now
                flight = self._flight = _Flight()
                lead = True
        if flight is not None:
            if lead:
                self._read(flight)
            else:
                flight.wait()
        with self._one:
            if self._set is not None and time.monotonic() - self._good > _KEYS_STALE:
                self._set = None
            if self._set is None:
                if flight is not None and flight.failure is not None:
                    raise flight.failure
                raise jwt.exceptions.PyJWKClientConnectionError("the keys were asked for less than 10 seconds ago")
            return self._set

    def _read(self, flight: _Flight) -> None:
        """The leader's read. However it ends, the flight is settled."""
        fresh: jwt.PyJWKSet | None = None
        failure: Exception | None = None
        try:
            fresh = jwt.PyJWKSet.from_dict(self.fetch_data())
        except jwt.exceptions.PyJWKClientError as e:
            failure = e
        except Exception as e:
            # PyJWT raises for a set with no usable key: an answer that is not the issuer's key
            # set. It is a failed read; the set held stays.
            failure = jwt.exceptions.PyJWKClientError(str(e))
        with self._one:
            if fresh is not None:
                self._set, self._good = fresh, time.monotonic()
            flight.failure = failure
            self._flight = None
        flight.done.set()


def _jwks_client(jwks_uri: str) -> JwkClient:
    client = _JWKS_CLIENTS.get(jwks_uri)
    if client is None:
        client = JwkClient(jwks_uri)
        _JWKS_CLIENTS[jwks_uri] = client
    return client


_JWKS_CLIENTS: dict[str, JwkClient] = {}


@dataclass
class _Held:
    good: float  # when the last fetch that answered was made
    keys: dict[str, list[Any]]


_PUBLISHED: dict[str, _Held] = {}
_TRIED: dict[str, float] = {}  # when the endpoint was last asked, answered or not
_FLIGHTS: dict[str, _Flight] = {}  # the read in progress for a URL, if any
_STATE = threading.Lock()  # guards the three above; never held while the network is waited on


def _read(jwks_uri: str, flight: _Flight) -> None:
    """The leader's read of a key set. However it ends, the flight is settled."""
    published: dict[str, list[Any]] | None = None
    failure: Exception | None = None
    try:
        published = mldsa.index_keys(_fetch_jwks(jwks_uri))
        if not published:
            # An answer with no usable key is not the issuer's key set: it neither replaces the set
            # held nor confirms it, so the held keys age toward the stale bound as after any failed read.
            published, failure = None, JwksUnreachable(f"{jwks_uri} published no ML-DSA-65 key")
    except Exception as e:
        failure = e if isinstance(e, JwksUnreachable) else JwksUnreachable(str(e))
    with _STATE:
        if published is not None:
            _PUBLISHED[jwks_uri] = _Held(time.monotonic(), published)
        flight.failure = failure
        if _FLIGHTS.get(jwks_uri) is flight:
            del _FLIGHTS[jwks_uri]
    flight.done.set()


def _keys_of(jwks_uri: str) -> Callable[[str], list[Any]]:
    """The ML-DSA-65 keys a JWKS publishes, by `kid`. Refetched past the TTL and
    for a `kid` it does not hold (a rotation), never more than once per floor
    and by one caller at a time, the others waiting on that read outside any
    lock; the set an answer publishes replaces the one held. A refetch that
    fails, or answers with no usable key, keeps the keys held only until they
    are older than the stale bound; with none held it raises."""

    def keys(kid: str) -> list[Any]:
        if not kid:
            return []
        lead = False
        flight: _Flight | None = None
        with _STATE:
            now = time.monotonic()
            held = _PUBLISHED.get(jwks_uri)
            if held is not None and now - held.good > _KEYS_STALE:
                del _PUBLISHED[jwks_uri]
                held = None
            due = held is None or now - held.good >= _KEYS_TTL or kid not in held.keys
            if due:
                flight = _FLIGHTS.get(jwks_uri)
                tried = _TRIED.get(jwks_uri)
                if flight is None and (tried is None or now - tried >= _KEYS_FLOOR):
                    _TRIED[jwks_uri] = now
                    flight = _FLIGHTS[jwks_uri] = _Flight()
                    lead = True
        if flight is not None:
            if lead:
                _read(jwks_uri, flight)
            else:
                flight.wait()
        with _STATE:
            held = _PUBLISHED.get(jwks_uri)
            if held is not None and time.monotonic() - held.good > _KEYS_STALE:
                del _PUBLISHED[jwks_uri]
                held = None
            if held is None:
                if flight is not None and flight.failure is not None:
                    raise flight.failure
                raise JwksUnreachable("the keys were asked for less than 10 seconds ago")
            return held.keys.get(kid, [])

    return keys


def reset_jwks_cache() -> None:
    """Drop cached signing keys — for tests and for key rotation."""
    _JWKS_CLIENTS.clear()
    with _STATE:
        _PUBLISHED.clear()
        _TRIED.clear()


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
