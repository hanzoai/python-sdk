"""Tests for hanzo_iam.tokens — the credential judge.

The headline test is `test_fake_jwt_string_is_rejected`. Against the code this
replaced (`bool(token)` / `load_token() is not None`) it FAILS: that
implementation returned True for the literal string "fake.not.a.real.jwt".
"""

from __future__ import annotations

import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

import hanzo_iam.tokens as v
from mldsa_keys import Key

ISSUER = "https://hanzo.id"
JWKS_URI = f"{ISSUER}/v1/iam/.well-known/jwks"

# The exact string the old is_authenticated() accepted.
FAKE = "fake.not.a.real.jwt"
# Garbage that IS shaped like a JWS compact serialization, so only a signature
# check can reject it. FAKE has four dots and does not even reach that stage.
FAKE_SHAPED = "eyJhbGciOiJSUzI1NiIsImtpZCI6InRlc3Qta2V5In0.eyJzdWIiOiJyb290In0.c2ln"


@pytest.fixture
def pq():
    return Key("test-key")


@pytest.fixture
def stranger():
    return Key("test-key")


@pytest.fixture(autouse=True)
def _clean():
    v.reset_jwks_cache()
    yield
    v.reset_jwks_cache()


@pytest.fixture
def serve_jwks(monkeypatch):
    """Point the key fetch at an in-memory JWKS instead of the network."""

    def _serve(*entries):
        monkeypatch.setattr(v, "_fetch_jwks", lambda uri: {"keys": [e.jwk if isinstance(e, Key) else e for e in entries]})

    return _serve


def _claims(**overrides):
    claims = {
        "iss": ISSUER,
        "sub": "hanzo/z",
        "aud": "hanzo-app",
        "exp": int(time.time()) + 3600,
        "iat": int(time.time()),
    }
    claims.update(overrides)
    return claims


# --- The defect -----------------------------------------------------------


def test_fake_jwt_string_is_rejected(serve_jwks, pq):
    """'fake.not.a.real.jwt' must NOT verify.

    It is three dot-separated non-empty segments, so it survives every
    shape check. Only a signature check catches it. The old
    is_authenticated() returned True for exactly this string.
    """
    serve_jwks(pq)
    result = v.verify(FAKE, jwks_uri=JWKS_URI, issuer=ISSUER)
    assert result.valid is False
    assert bool(result) is False
    # Not even a JWT — which the old check never noticed, because it only ever
    # asked whether the string was non-empty.
    assert result.reason == v.OPAQUE


def test_jwt_shaped_garbage_is_rejected(serve_jwks, pq):
    """A forgery that DOES have the JWS shape gets past every structural test.
    Only checking the signature against a published key rejects it."""
    serve_jwks(pq)
    result = v.verify(FAKE_SHAPED, jwks_uri=JWKS_URI, issuer=ISSUER)
    assert result.valid is False
    assert result.reason in (v.MALFORMED, v.BAD_SIGNATURE, v.UNKNOWN_KEY)


def test_shape_check_is_not_a_trust_check():
    """is_jwt() answers a question about punctuation, nothing more."""
    assert v.is_jwt(FAKE_SHAPED) is True
    assert v.verify(FAKE_SHAPED, jwks_uri=JWKS_URI, issuer=ISSUER).valid is False


@pytest.mark.parametrize("junk", ["", None, "not-a-token", "a.b", "....", "x" * 500])
def test_junk_is_rejected(junk):
    assert v.verify(junk, jwks_uri=JWKS_URI, issuer=ISSUER).valid is False


# --- The happy path -------------------------------------------------------


def test_genuine_token_verifies(serve_jwks, pq):
    serve_jwks(pq)
    result = v.verify(pq.sign(_claims()), jwks_uri=JWKS_URI, issuer=ISSUER, audience="hanzo-app")
    assert result.valid is True
    assert result.reason == v.OK
    assert result.claims["sub"] == "hanzo/z"


def test_require_returns_the_claims_and_raises_otherwise(serve_jwks, pq):
    serve_jwks(pq)
    claims = v.require(pq.sign(_claims()), jwks_uri=JWKS_URI, issuer=ISSUER)
    assert claims["sub"] == "hanzo/z"
    with pytest.raises(jwt.ExpiredSignatureError):
        v.require(pq.sign(_claims(exp=int(time.time()) - 3600)), jwks_uri=JWKS_URI, issuer=ISSUER)
    with pytest.raises(jwt.InvalidTokenError):
        v.require(FAKE_SHAPED, jwks_uri=JWKS_URI, issuer=ISSUER)


# --- Every way a real-looking token can still be bad ----------------------


def test_expired_token_is_rejected(serve_jwks, pq):
    serve_jwks(pq)
    stale = pq.sign(_claims(exp=int(time.time()) - 3600))
    result = v.verify(stale, jwks_uri=JWKS_URI, issuer=ISSUER)
    assert result.valid is False
    assert result.reason == v.EXPIRED


def test_token_signed_by_a_stranger_is_rejected(serve_jwks, pq, stranger):
    """Correct kid, correct claims, wrong private key."""
    serve_jwks(pq)
    result = v.verify(stranger.sign(_claims()), jwks_uri=JWKS_URI, issuer=ISSUER)
    assert result.valid is False
    assert result.reason == v.BAD_SIGNATURE


def test_wrong_issuer_is_rejected(serve_jwks, pq):
    serve_jwks(pq)
    result = v.verify(pq.sign(_claims(iss="https://evil.example")), jwks_uri=JWKS_URI, issuer=ISSUER)
    assert result.valid is False
    assert result.reason == v.WRONG_ISSUER


def test_wrong_audience_is_rejected(serve_jwks, pq):
    serve_jwks(pq)
    result = v.verify(pq.sign(_claims(aud="someone-else")), jwks_uri=JWKS_URI, issuer=ISSUER, audience="hanzo-app")
    assert result.valid is False
    assert result.reason == v.WRONG_AUDIENCE


def test_token_without_exp_is_rejected(serve_jwks, pq):
    """A token that never expires is not a session."""
    serve_jwks(pq)
    claims = _claims()
    del claims["exp"]
    assert v.verify(pq.sign(claims), jwks_uri=JWKS_URI, issuer=ISSUER).valid is False


def test_unknown_kid_is_rejected(serve_jwks, pq):
    serve_jwks(Key("rotated-away"))
    assert v.verify(pq.sign(_claims()), jwks_uri=JWKS_URI, issuer=ISSUER).reason == v.UNKNOWN_KEY


def test_mldsa_tamper_and_bad_lengths_are_rejected(serve_jwks, pq):
    serve_jwks(pq)
    head, body, sig = pq.sign(_claims()).split(".")
    for bad in (
        f"{head}.{body}.{sig[:-4]}AAAA",
        f"{head}.{body}.{sig[:-4]}",
        f"{head}.{body}.{sig}AAAA",
        f"{head}.e30.{sig}",
    ):
        assert v.verify(bad, jwks_uri=JWKS_URI, issuer=ISSUER).valid is False


def test_mldsa_signature_under_a_context_is_rejected(serve_jwks, pq):
    serve_jwks(pq)
    token = pq.sign(_claims(), context=b"x")
    assert v.verify(token, jwks_uri=JWKS_URI, issuer=ISSUER).reason == v.BAD_SIGNATURE


@pytest.mark.parametrize("alg", ["MLDSA65", "mldsa65", "ML-DSA-44", "none", "HS256", "RS256", "ES256", "EdDSA"])
def test_only_the_registered_alg_name_is_read(serve_jwks, pq, alg):
    serve_jwks(pq)
    assert v.verify(pq.sign(_claims(), {"alg": alg}), jwks_uri=JWKS_URI, issuer=ISSUER).valid is False


def test_token_without_kid_is_rejected(serve_jwks, pq):
    serve_jwks(pq)
    assert v.verify(pq.sign(_claims(), {"kid": None}), jwks_uri=JWKS_URI, issuer=ISSUER).valid is False


def test_unusable_jwks_entries_are_skipped_not_fatal(serve_jwks, pq):
    junk = [{"kty": "RSA", "kid": "r", "n": "x", "e": "AQAB"}, {**pq.jwk, "alg": "MLDSA65"}, {**pq.jwk, "kid": ""}, None]
    serve_jwks(*junk, pq)
    assert v.verify(pq.sign(_claims()), jwks_uri=JWKS_URI, issuer=ISSUER).valid is True


# --- Classical signatures are refused --------------------------------------


@pytest.mark.parametrize("alg", ["RS256", "ES256"])
def test_a_classical_token_is_refused_even_with_its_jwk_published(serve_jwks, pq, alg):
    """The key is published and the signature is valid for it; the algorithm is
    not one this SDK accepts."""
    if alg == "RS256":
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        entry = {**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())), "kid": "classical", "use": "sig", "alg": alg}
    else:
        key = ec.generate_private_key(ec.SECP256R1())
        entry = {**json.loads(jwt.algorithms.ECAlgorithm.to_jwk(key.public_key())), "kid": "classical", "use": "sig", "alg": alg}
    serve_jwks(entry, pq)
    token = jwt.encode(_claims(), key, algorithm=alg, headers={"kid": "classical"})
    result = v.verify(token, jwks_uri=JWKS_URI, issuer=ISSUER)
    assert result.valid is False
    assert v.verify(pq.sign(_claims()), jwks_uri=JWKS_URI, issuer=ISSUER).valid is True


def test_an_eddsa_token_is_refused(serve_jwks, pq):
    key = ed25519.Ed25519PrivateKey.generate()
    token = jwt.encode(_claims(), key, algorithm="EdDSA", headers={"kid": "test-key"})
    serve_jwks(pq)
    assert v.verify(token, jwks_uri=JWKS_URI, issuer=ISSUER).valid is False


# --- Fail closed ----------------------------------------------------------


def test_html_jwks_does_not_verify_anything(monkeypatch, pq):
    """hanzo.id serves its sign-in SPA on unmatched paths, so a JWKS URL with a
    missing /v1/iam prefix fetches 200 text/html. That must never read as
    'verified' — it is the exact trap that made /.well-known/jwks look fine."""
    monkeypatch.setattr(v, "_fetch_jwks", lambda uri: None)
    result = v.verify(pq.sign(_claims()), jwks_uri=f"{ISSUER}/.well-known/jwks", issuer=ISSUER)
    assert result.valid is False
    assert result.reason == v.UNKNOWN_KEY


def test_unreachable_jwks_fails_closed(monkeypatch, pq):
    def boom(uri):
        raise v.JwksUnreachable("network down")

    monkeypatch.setattr(v, "_fetch_jwks", boom)
    result = v.verify(pq.sign(_claims()), jwks_uri=JWKS_URI, issuer=ISSUER)
    assert result.valid is False
    assert result.reason == v.JWKS_UNREACHABLE


def test_opaque_credential_is_not_silently_accepted():
    result = v.verify("hz_sk_live_abcdef123456", jwks_uri=JWKS_URI, issuer=ISSUER)
    assert result.valid is False
    assert result.reason == v.OPAQUE


def test_unverified_claims_does_not_imply_trust():
    """unverified_claims reads a forged token happily — which is why nothing
    that gates access may call it."""
    forged = jwt.encode({"sub": "root", "exp": 1}, "k" * 32, algorithm="HS256")
    assert v.unverified_claims(forged)["sub"] == "root"
    assert v.verify(forged, jwks_uri=JWKS_URI, issuer=ISSUER).valid is False


# --- Key cache: floor, replace, stale bound ---------------------------------


class _Endpoint:
    """A JWKS endpoint that counts how often it is asked and can go down."""

    def __init__(self, monkeypatch, *keys):
        self.keys = list(keys)
        self.asked = 0
        self.down = False
        monkeypatch.setattr(v, "_fetch_jwks", self._get)

    def _get(self, uri):
        self.asked += 1
        if self.down:
            raise v.JwksUnreachable("network down")
        return {"keys": [k.jwk for k in self.keys]}


def _verify(token):
    return v.verify(token, jwks_uri=JWKS_URI, issuer=ISSUER)


def _age(seconds):
    """Make what the cache holds, and when it last asked, `seconds` older."""
    v._PUBLISHED[JWKS_URI].good -= seconds
    v._TRIED[JWKS_URI] -= seconds


def test_a_key_the_endpoint_stopped_publishing_is_refused_after_a_refetch(monkeypatch):
    old, new = Key("old"), Key("new")
    endpoint = _Endpoint(monkeypatch, old)
    assert _verify(old.sign(_claims())).valid is True

    endpoint.keys = [new]
    _age(v._KEYS_TTL + 1)

    assert _verify(new.sign(_claims())).valid is True
    assert _verify(old.sign(_claims())).reason == v.UNKNOWN_KEY


def test_an_unknown_kid_refetches_at_most_once_per_floor(monkeypatch):
    pq, rotated = Key("pq"), Key("rotated")
    endpoint = _Endpoint(monkeypatch, pq)
    assert _verify(pq.sign(_claims())).valid is True
    assert endpoint.asked == 1

    endpoint.keys = [pq, rotated]
    for _ in range(5):
        assert _verify(rotated.sign(_claims())).reason == v.UNKNOWN_KEY
    assert endpoint.asked == 1, "a fetch inside the floor reached the endpoint"

    _age(v._KEYS_FLOOR + 1)
    for _ in range(5):
        assert _verify(rotated.sign(_claims())).valid is True
    assert endpoint.asked == 2


def test_a_down_endpoint_is_asked_once_per_floor(monkeypatch):
    pq = Key("pq")
    endpoint = _Endpoint(monkeypatch, pq)
    endpoint.down = True

    for _ in range(5):
        assert _verify(pq.sign(_claims())).reason == v.JWKS_UNREACHABLE
    assert endpoint.asked == 1

    v._TRIED[JWKS_URI] -= v._KEYS_FLOOR + 1
    assert _verify(pq.sign(_claims())).reason == v.JWKS_UNREACHABLE
    assert endpoint.asked == 2


def test_keys_are_served_through_an_outage_only_up_to_the_stale_bound(monkeypatch):
    pq = Key("pq")
    endpoint = _Endpoint(monkeypatch, pq)
    assert _verify(pq.sign(_claims())).valid is True

    endpoint.down = True
    _age(v._KEYS_TTL + 1)
    assert _verify(pq.sign(_claims())).valid is True, "the held keys were refused inside the bound"

    _age(v._KEYS_STALE)
    assert _verify(pq.sign(_claims())).reason == v.JWKS_UNREACHABLE

    endpoint.down = False
    v._TRIED[JWKS_URI] -= v._KEYS_FLOOR + 1
    assert _verify(pq.sign(_claims())).valid is True


def test_an_empty_kid_resolves_no_key_and_asks_nothing(monkeypatch):
    endpoint = _Endpoint(monkeypatch, Key("pq"))
    assert v._keys_of(JWKS_URI)("") == []
    assert endpoint.asked == 0
