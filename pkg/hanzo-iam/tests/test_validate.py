"""The two call sites that judge a bearer — the FastAPI dependency and
AsyncIAMClient.validate_token — accept an ML-DSA-65 token from the issuer's
published key and nothing else."""

from __future__ import annotations

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from mldsa_keys import Key

import hanzo_iam.tokens as tokens
from hanzo_iam.async_client import AsyncIAMClient
from hanzo_iam.config import IAMConfig
from hanzo_iam.fastapi import _validate_token, configure

ISSUER = "https://hanzo.id"


@pytest.fixture
def pq(monkeypatch):
    key = Key("test-key")
    tokens.reset_jwks_cache()
    monkeypatch.setattr(tokens, "_fetch_jwks", lambda uri: {"keys": [key.jwk]})
    yield key
    tokens.reset_jwks_cache()


def _claims(**overrides):
    claims = {"iss": ISSUER, "sub": "hanzo/z", "aud": "app-id", "exp": int(time.time()) + 3600}
    claims.update(overrides)
    return claims


@pytest.mark.asyncio
async def test_fastapi_accepts_an_mldsa_token(pq):
    configure(client_id="app-id", client_secret="s", org="hanzo")
    assert (await _validate_token(pq.sign(_claims()))).sub == "hanzo/z"


@pytest.mark.asyncio
async def test_fastapi_refuses_expired_foreign_and_classical_tokens(pq):
    configure(client_id="app-id", client_secret="s", org="hanzo")
    classical = jwt.encode(_claims(), rsa.generate_private_key(public_exponent=65537, key_size=2048), algorithm="RS256", headers={"kid": "test-key"})
    for token in (
        pq.sign(_claims(exp=int(time.time()) - 3600)),
        pq.sign(_claims(aud="someone-else")),
        pq.sign(_claims(iss="https://evil.example")),
        Key("test-key").sign(_claims()),
        classical,
    ):
        with pytest.raises(HTTPException) as refused:
            await _validate_token(token)
        assert refused.value.status_code == 401


@pytest.mark.asyncio
async def test_async_client_validates_an_mldsa_token(pq):
    client = AsyncIAMClient(config=IAMConfig(server_url=ISSUER, client_id="app-id", organization="hanzo"))
    assert (await client.validate_token(pq.sign(_claims()))).sub == "hanzo/z"
    with pytest.raises(jwt.ExpiredSignatureError):
        await client.validate_token(pq.sign(_claims(exp=int(time.time()) - 3600)))
    with pytest.raises(jwt.InvalidTokenError):
        await client.validate_token(pq.sign(_claims(aud="someone-else")))
    with pytest.raises(jwt.InvalidTokenError):
        await client.validate_token(Key("test-key").sign(_claims()))
