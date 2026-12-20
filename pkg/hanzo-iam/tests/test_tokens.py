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
from cryptography.hazmat.primitives.asymmetric import rsa

import hanzo_iam.tokens as v
from mldsa_keys import Key

ISSUER = "https://hanzo.id"
JWKS_URI = f"{ISSUER}/v1/iam/.well-known/jwks"

# The exact string the old is_authenticated() accepted.
FAKE = "fake.not.a.real.jwt"
# Garbage that IS shaped like a JWS compact serialization, so only a signature
# check can reject it. FAKE has four dots and does not even reach that stage.
FAKE_SHAPED = "eyJhbGciOiJSUzI1NiIsImtpZCI6InRlc3Qta2V5In0.eyJzdWIiOiJyb290In0.c2ln"


@pytest.fixture(scope="module")
def keypair():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="module")
def other_keypair():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwks(key, kid="test-key"):
    pub = key.public_key()
    algo = jwt.algorithms.RSAAlgorithm
    data = json.loads(algo.to_jwk(pub))
    data.update({"kid": kid, "use": "sig", "alg": "RS256"})
    return {"keys": [data]}


def _token(key, kid="test-key", **overrides):
    claims = {
        "iss": ISSUER,
        "sub": "hanzo/z",
        "aud": "hanzo-app",
        "exp": int(time.time()) + 3600,
        "iat": int(time.time()),
    }
    claims.update(overrides)
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})


@pytest.fixture(autouse=True)
def _clean():
    v.reset_jwks_cache()
    yield
    v.reset_jwks_cache()


@pytest.fixture
def serve_jwks(monkeypatch):
    """Point the key fetch at an in-memory JWKS instead of the network."""

    def _serve(document):
        # The fetch hands back the parsed JSON dict; get_jwk_set builds the
        # PyJWKSet itself.
        monkeypatch.setattr(v, "_fetch_jwks", lambda uri: document)

    return _serve


# --- The defect -----------------------------------------------------------


def test_fake_jwt_string_is_rejected(serve_jwks, keypair):
    """'fake.not.a.real.jwt' must NOT verify.

    It is three dot-separated non-empty segments, so it survives every
    shape check. Only a signature check catches it. The old
    is_authenticated() returned True for exactly this string.
    """
    serve_jwks(_jwks(keypair))
    result = v.verify(FAKE, jwks_uri=JWKS_URI, issuer=ISSUER)
    assert result.valid is False
    assert bool(result) is False
    # Not even a JWT — which the old check never noticed, because it only ever
    # asked whether the string was non-empty.
    assert result.reason == v.OPAQUE


def test_jwt_shaped_garbage_is_rejected(serve_jwks, keypair):
    """A forgery that DOES have the JWS shape gets past every structural test.
    Only checking the signature against a published key rejects it."""
    serve_jwks(_jwks(keypair))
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


def test_genuine_token_verifies(serve_jwks, keypair):
    serve_jwks(_jwks(keypair))
    result = v.verify(_token(keypair), jwks_uri=JWKS_URI, issuer=ISSUER, audience="hanzo-app")
    assert result.valid is True
    assert result.reason == v.OK
    assert result.claims["sub"] == "hanzo/z"


# --- Every way a real-looking token can still be bad ----------------------


def test_expired_token_is_rejected(serve_jwks, keypair):
    serve_jwks(_jwks(keypair))
    stale = _token(keypair, exp=int(time.time()) - 3600)
    result = v.verify(stale, jwks_uri=JWKS_URI, issuer=ISSUER)
    assert result.valid is False
    assert result.reason == v.EXPIRED


def test_token_signed_by_a_stranger_is_rejected(serve_jwks, keypair, other_keypair):
    """Correct kid, correct claims, wrong private key."""
    serve_jwks(_jwks(keypair))
    forged = _token(other_keypair)
    result = v.verify(forged, jwks_uri=JWKS_URI, issuer=ISSUER)
    assert result.valid is False
    assert result.reason == v.BAD_SIGNATURE


def test_wrong_issuer_is_rejected(serve_jwks, keypair):
    serve_jwks(_jwks(keypair))
    result = v.verify(_token(keypair, iss="https://evil.example"), jwks_uri=JWKS_URI, issuer=ISSUER)
    assert result.valid is False
    assert result.reason == v.WRONG_ISSUER


def test_wrong_audience_is_rejected(serve_jwks, keypair):
    serve_jwks(_jwks(keypair))
    result = v.verify(
        _token(keypair, aud="someone-else"), jwks_uri=JWKS_URI, issuer=ISSUER, audience="hanzo-app"
    )
    assert result.valid is False
    assert result.reason == v.WRONG_AUDIENCE


def test_alg_none_token_is_rejected(serve_jwks, keypair):
    """The classic bypass: re-sign the claims with alg=none."""
    serve_jwks(_jwks(keypair))
    unsigned = jwt.encode({"iss": ISSUER, "sub": "hanzo/z", "exp": int(time.time()) + 3600},
                          key=None, algorithm="none", headers={"kid": "test-key"})
    assert v.verify(unsigned, jwks_uri=JWKS_URI, issuer=ISSUER).valid is False


def test_token_without_exp_is_rejected(serve_jwks, keypair):
    """A token that never expires is not a session."""
    serve_jwks(_jwks(keypair))
    claims = {"iss": ISSUER, "sub": "hanzo/z"}
    forever = jwt.encode(claims, keypair, algorithm="RS256", headers={"kid": "test-key"})
    assert v.verify(forever, jwks_uri=JWKS_URI, issuer=ISSUER).valid is False


def test_unknown_kid_is_rejected(serve_jwks, keypair):
    serve_jwks(_jwks(keypair, kid="rotated-away"))
    assert v.verify(_token(keypair), jwks_uri=JWKS_URI, issuer=ISSUER).reason == v.UNKNOWN_KEY


# --- Fail closed ----------------------------------------------------------


def test_html_jwks_does_not_verify_anything(monkeypatch, keypair):
    """hanzo.id serves its sign-in SPA on unmatched paths, so a JWKS URL with a
    missing /v1/iam prefix fetches 200 text/html. That must never read as
    'verified' — it is the exact trap that made /.well-known/jwks look fine."""

    monkeypatch.setattr(v, "_fetch_jwks", lambda uri: None)
    result = v.verify(_token(keypair), jwks_uri=f"{ISSUER}/.well-known/jwks", issuer=ISSUER)
    assert result.valid is False
    assert result.reason == v.UNKNOWN_KEY


def test_unreachable_jwks_fails_closed(monkeypatch, keypair):
    def boom(uri):
        raise v.JwksUnreachable("network down")

    monkeypatch.setattr(v, "_fetch_jwks", boom)
    result = v.verify(_token(keypair), jwks_uri=JWKS_URI, issuer=ISSUER)
    assert result.valid is False
    assert result.reason == v.JWKS_UNREACHABLE


def test_opaque_credential_is_not_silently_accepted():
    result = v.verify("hz_sk_live_abcdef123456", jwks_uri=JWKS_URI, issuer=ISSUER)
    assert result.valid is False
    assert result.reason == v.OPAQUE


def test_alg_none_is_not_in_the_accepted_list():
    assert "none" not in [a.lower() for a in v.ALGORITHMS]


def test_unverified_claims_does_not_imply_trust():
    """unverified_claims reads a forged token happily — which is why nothing
    that gates access may call it."""
    forged = jwt.encode({"sub": "root", "exp": 1}, "k" * 32, algorithm="HS256")
    assert v.unverified_claims(forged)["sub"] == "root"
    assert v.verify(forged, jwks_uri=JWKS_URI, issuer=ISSUER).valid is False


# --- ML-DSA-65: the signature IAM issues ----------------------------------


@pytest.fixture
def pq():
    return Key("pq-key")


@pytest.fixture
def serve_pq(monkeypatch):
    """Point the ML-DSA key fetch at an in-memory JWKS instead of the network."""

    def _serve(*keys):
        monkeypatch.setattr(v, "_fetch_jwks", lambda uri: {"keys": [k.jwk for k in keys]})

    return _serve


def _pq_claims(**overrides):
    claims = {
        "iss": ISSUER,
        "sub": "hanzo/z",
        "aud": "hanzo-app",
        "exp": int(time.time()) + 3600,
        "iat": int(time.time()),
    }
    claims.update(overrides)
    return claims


def test_mldsa_token_verifies_through_the_published_key(serve_pq, pq):
    serve_pq(pq)
    result = v.verify(pq.sign(_pq_claims()), jwks_uri=JWKS_URI, issuer=ISSUER, audience="hanzo-app")
    assert result.valid is True
    assert result.reason == v.OK
    assert result.claims["sub"] == "hanzo/z"


def test_mldsa_claims_are_checked(serve_pq, pq):
    serve_pq(pq)
    now = int(time.time())
    expired = v.verify(pq.sign(_pq_claims(exp=now - 3600)), jwks_uri=JWKS_URI, issuer=ISSUER)
    assert expired.reason == v.EXPIRED
    foreign = v.verify(pq.sign(_pq_claims(iss="https://evil.example")), jwks_uri=JWKS_URI, issuer=ISSUER)
    assert foreign.reason == v.WRONG_ISSUER
    other = v.verify(pq.sign(_pq_claims(aud="x")), jwks_uri=JWKS_URI, issuer=ISSUER, audience="hanzo-app")
    assert other.reason == v.WRONG_AUDIENCE
    claims = _pq_claims()
    del claims["exp"]
    assert v.verify(pq.sign(claims), jwks_uri=JWKS_URI, issuer=ISSUER).valid is False


def test_mldsa_token_signed_by_a_stranger_is_rejected(serve_pq, pq):
    serve_pq(pq)
    forged = Key("pq-key").sign(_pq_claims())
    assert v.verify(forged, jwks_uri=JWKS_URI, issuer=ISSUER).reason == v.BAD_SIGNATURE


def test_mldsa_tamper_and_bad_lengths_are_rejected(serve_pq, pq):
    serve_pq(pq)
    head, body, sig = pq.sign(_pq_claims()).split(".")
    for bad in (
        f"{head}.{body}.{sig[:-4]}AAAA",
        f"{head}.{body}.{sig[:-4]}",
        f"{head}.{body}.{sig}AAAA",
        f"{head}.e30.{sig}",
    ):
        assert v.verify(bad, jwks_uri=JWKS_URI, issuer=ISSUER).valid is False


def test_mldsa_signature_under_a_context_is_rejected(serve_pq, pq):
    serve_pq(pq)
    token = pq.sign(_pq_claims(), context=b"x")
    assert v.verify(token, jwks_uri=JWKS_URI, issuer=ISSUER).reason == v.BAD_SIGNATURE


@pytest.mark.parametrize("alg", ["MLDSA65", "mldsa65", "ML-DSA-44", "none", "HS256"])
def test_only_the_registered_alg_name_is_read(serve_pq, pq, alg):
    serve_pq(pq)
    assert v.verify(pq.sign(_pq_claims(), {"alg": alg}), jwks_uri=JWKS_URI, issuer=ISSUER).valid is False


def test_mldsa_token_without_kid_or_with_unknown_kid_is_rejected(serve_pq, pq):
    serve_pq(pq)
    assert v.verify(pq.sign(_pq_claims(), {"kid": None}), jwks_uri=JWKS_URI, issuer=ISSUER).valid is False
    unknown = v.verify(pq.sign(_pq_claims(), {"kid": "rotated-away"}), jwks_uri=JWKS_URI, issuer=ISSUER)
    assert unknown.reason == v.UNKNOWN_KEY


def test_unusable_jwks_entries_are_skipped_not_fatal(monkeypatch, pq):
    junk = [{"kty": "RSA", "kid": "r", "n": "x", "e": "AQAB"}, {**pq.jwk, "alg": "MLDSA65"}, {**pq.jwk, "kid": ""}, None]
    monkeypatch.setattr(v, "_fetch_jwks", lambda uri: {"keys": [*junk, pq.jwk]})
    assert v.verify(pq.sign(_pq_claims()), jwks_uri=JWKS_URI, issuer=ISSUER).valid is True


def test_mldsa_unreachable_jwks_fails_closed(monkeypatch, pq):
    def boom(uri):
        raise v.JwksUnreachable("network down")

    monkeypatch.setattr(v, "_fetch_jwks", boom)
    assert v.verify(pq.sign(_pq_claims()), jwks_uri=JWKS_URI, issuer=ISSUER).reason == v.JWKS_UNREACHABLE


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
    assert _verify(old.sign(_pq_claims())).valid is True

    endpoint.keys = [new]
    _age(v._KEYS_TTL + 1)

    assert _verify(new.sign(_pq_claims())).valid is True
    assert _verify(old.sign(_pq_claims())).reason == v.UNKNOWN_KEY


def test_an_unknown_kid_refetches_at_most_once_per_floor(monkeypatch):
    pq, rotated = Key("pq"), Key("rotated")
    endpoint = _Endpoint(monkeypatch, pq)
    assert _verify(pq.sign(_pq_claims())).valid is True
    assert endpoint.asked == 1

    endpoint.keys = [pq, rotated]
    for _ in range(5):
        assert _verify(rotated.sign(_pq_claims())).reason == v.UNKNOWN_KEY
    assert endpoint.asked == 1, "a fetch inside the floor reached the endpoint"

    _age(v._KEYS_FLOOR + 1)
    for _ in range(5):
        assert _verify(rotated.sign(_pq_claims())).valid is True
    assert endpoint.asked == 2


def test_a_down_endpoint_is_asked_once_per_floor(monkeypatch):
    pq = Key("pq")
    endpoint = _Endpoint(monkeypatch, pq)
    endpoint.down = True

    for _ in range(5):
        assert _verify(pq.sign(_pq_claims())).reason == v.JWKS_UNREACHABLE
    assert endpoint.asked == 1

    v._TRIED[JWKS_URI] -= v._KEYS_FLOOR + 1
    assert _verify(pq.sign(_pq_claims())).reason == v.JWKS_UNREACHABLE
    assert endpoint.asked == 2


def test_keys_are_served_through_an_outage_only_up_to_the_stale_bound(monkeypatch):
    pq = Key("pq")
    endpoint = _Endpoint(monkeypatch, pq)
    assert _verify(pq.sign(_pq_claims())).valid is True

    endpoint.down = True
    _age(v._KEYS_TTL + 1)
    assert _verify(pq.sign(_pq_claims())).valid is True, "the held keys were refused inside the bound"

    _age(v._KEYS_STALE)
    assert _verify(pq.sign(_pq_claims())).reason == v.JWKS_UNREACHABLE

    endpoint.down = False
    v._TRIED[JWKS_URI] -= v._KEYS_FLOOR + 1
    assert _verify(pq.sign(_pq_claims())).valid is True


def test_an_empty_kid_resolves_no_key_and_asks_nothing(monkeypatch):
    endpoint = _Endpoint(monkeypatch, Key("pq"))
    assert v._keys_of(JWKS_URI)("") == []
    assert endpoint.asked == 0


def _classical_endpoint(monkeypatch, *keys):
    """The network under JwkClient: publishes `keys` (kid, rsa key) and counts asks."""
    state = {"asked": 0, "down": False, "keys": list(keys)}

    def fetch(uri):
        state["asked"] += 1
        if state["down"]:
            raise v.JwksUnreachable("network down")
        return {"keys": [_jwks(key, kid)["keys"][0] for kid, key in state["keys"]]}

    monkeypatch.setattr(v, "_fetch_jwks", fetch)
    return state


def test_a_classical_key_the_endpoint_stopped_publishing_is_refused(monkeypatch, keypair, other_keypair):
    state = _classical_endpoint(monkeypatch, ("old", keypair))
    client = v.JwkClient(JWKS_URI)
    assert client.get_signing_key("old").key_id == "old"

    state["keys"] = [("new", other_keypair)]
    client._good -= v._KEYS_TTL + 1
    client._asked -= v._KEYS_TTL + 1

    assert client.get_signing_key("new").key_id == "new"
    with pytest.raises(jwt.exceptions.PyJWKClientError):
        client.get_signing_key("old")


def test_a_classical_unknown_kid_refetches_at_most_once_per_floor(monkeypatch, keypair):
    state = _classical_endpoint(monkeypatch, ("k", keypair))
    client = v.JwkClient(JWKS_URI)
    client.get_signing_key("k")
    assert state["asked"] == 1

    for _ in range(5):
        with pytest.raises(jwt.exceptions.PyJWKClientError):
            client.get_signing_key("nobody")
    assert state["asked"] == 1

    client._asked -= v._KEYS_FLOOR + 1
    with pytest.raises(jwt.exceptions.PyJWKClientError):
        client.get_signing_key("nobody")
    assert state["asked"] == 2


def test_classical_keys_are_served_through_an_outage_only_up_to_the_stale_bound(monkeypatch, keypair):
    state = _classical_endpoint(monkeypatch, ("k", keypair))
    client = v.JwkClient(JWKS_URI)
    client.get_signing_key("k")

    state["down"] = True
    client._good -= v._KEYS_TTL + 1
    client._asked -= v._KEYS_TTL + 1
    assert client.get_signing_key("k").key_id == "k"

    client._good -= v._KEYS_STALE
    client._asked -= v._KEYS_FLOOR + 1
    with pytest.raises(jwt.exceptions.PyJWKClientConnectionError):
        client.get_signing_key("k")


# --- A 200 with no usable key is not the issuer's key set ---------------------


def test_a_200_with_no_usable_key_never_replaces_the_held_set(monkeypatch):
    pq = Key("pq")
    endpoint = _Endpoint(monkeypatch, pq)
    assert _verify(pq.sign(_pq_claims())).valid is True

    endpoint.keys = []
    _age(v._KEYS_TTL + 1)
    assert _verify(pq.sign(_pq_claims())).valid is True, "an empty answer replaced the keys held"
    assert endpoint.asked == 2

    _age(v._KEYS_FLOOR + 1)
    assert _verify(pq.sign(_pq_claims())).valid is True
    assert endpoint.asked == 3

    _age(v._KEYS_STALE)
    assert _verify(pq.sign(_pq_claims())).reason == v.JWKS_UNREACHABLE

    endpoint.keys = [pq]
    v._TRIED[JWKS_URI] -= v._KEYS_FLOOR + 1
    assert _verify(pq.sign(_pq_claims())).valid is True


def test_a_first_read_with_no_usable_key_trusts_nothing(monkeypatch):
    pq = Key("pq")
    _Endpoint(monkeypatch)
    assert _verify(pq.sign(_pq_claims())).reason == v.JWKS_UNREACHABLE


def test_a_classical_200_with_no_usable_key_never_replaces_the_held_set(monkeypatch, keypair):
    state = _classical_endpoint(monkeypatch, ("k", keypair))
    client = v.JwkClient(JWKS_URI)
    assert client.get_signing_key("k").key_id == "k"

    state["keys"] = []
    client._good -= v._KEYS_TTL + 1
    client._asked -= v._KEYS_TTL + 1
    assert client.get_signing_key("k").key_id == "k", "an empty answer replaced the keys held"
    assert state["asked"] == 2

    client._good -= v._KEYS_STALE
    client._asked -= v._KEYS_FLOOR + 1
    with pytest.raises(jwt.exceptions.PyJWKClientError):
        client.get_signing_key("k")
