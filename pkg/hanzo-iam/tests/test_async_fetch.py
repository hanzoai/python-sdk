"""The key fetch never blocks the event loop.

A real HTTP endpoint that answers slowly stands in for the issuer. While it
holds a fetch open, a ticker on the same loop must keep running, callers that
need the same fetch share one request, and a key already held answers at once.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException

import hanzo_iam.fastapi as web
import hanzo_iam.tokens as tokens
from hanzo_iam.async_client import AsyncIAMClient
from hanzo_iam.config import IAMConfig
from hanzo_iam.fastapi import configure

DELAY = 1.0


class Endpoint:
    """A JWKS endpoint on loopback: counts requests, answers after `delay`."""

    def __init__(self):
        self.asked = 0
        self.delay = 0.0
        self.status = 200
        self.keys: list[dict] = []
        endpoint = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                endpoint.asked += 1
                time.sleep(endpoint.delay)
                body = json.dumps({"keys": endpoint.keys}).encode()
                self.send_response(endpoint.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/jwks"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def publish(self, *keys: tuple[str, rsa.RSAPrivateKey]) -> None:
        out = []
        for kid, key in keys:
            data = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
            data.update({"kid": kid, "use": "sig", "alg": "RS256"})
            out.append(data)
        self.keys = out

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def endpoint():
    e = Endpoint()
    yield e
    e.close()


@pytest.fixture(scope="module")
def signer():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _token(key, kid, aud="app-id"):
    claims = {"iss": "https://hanzo.id", "sub": "hanzo/z", "aud": aud, "exp": int(time.time()) + 3600}
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})


async def _ticking(work):
    """Run `work` while a ticker runs on the same loop; the longest gap between ticks."""
    gaps: list[float] = []
    done = asyncio.Event()

    async def tick():
        last = time.monotonic()
        while not done.is_set():
            await asyncio.sleep(0.005)
            now = time.monotonic()
            gaps.append(now - last)
            last = now

    ticker = asyncio.create_task(tick())
    try:
        result = await work
    finally:
        done.set()
        await ticker
    return result, max(gaps)


@pytest.mark.asyncio
async def test_the_loop_keeps_running_while_the_keys_are_fetched(endpoint, signer):
    endpoint.publish(("k", signer))
    endpoint.delay = DELAY
    client = tokens.JwkClient(endpoint.url)

    started = time.monotonic()
    key, gap = await _ticking(client.get_signing_key_from_jwt_async(_token(signer, "k")))

    assert key.key_id == "k"
    assert time.monotonic() - started >= DELAY, "the fetch did not take the delay, the test proves nothing"
    assert gap < DELAY / 2, f"the loop stalled for {gap:.2f}s during the fetch"


@pytest.mark.asyncio
async def test_concurrent_async_verifications_with_an_unknown_kid_fetch_once(endpoint, signer):
    endpoint.publish(("k", signer))
    endpoint.delay = 0.3
    client = tokens.JwkClient(endpoint.url)
    stranger = _token(signer, "nobody")

    outcomes = await asyncio.gather(
        *(client.get_signing_key_from_jwt_async(stranger) for _ in range(8)), return_exceptions=True
    )

    assert all(isinstance(o, jwt.exceptions.PyJWKClientError) for o in outcomes), outcomes
    assert endpoint.asked == 1


@pytest.mark.asyncio
async def test_concurrent_async_verifications_of_a_published_kid_fetch_once(endpoint, signer):
    endpoint.publish(("k", signer))
    endpoint.delay = 0.3
    client = tokens.JwkClient(endpoint.url)

    keys = await asyncio.gather(*(client.get_signing_key_from_jwt_async(_token(signer, "k")) for _ in range(8)))

    assert {k.key_id for k in keys} == {"k"}
    assert endpoint.asked == 1


@pytest.mark.asyncio
async def test_a_down_endpoint_is_asked_once_by_concurrent_async_verifications(endpoint, signer):
    endpoint.status = 500
    endpoint.delay = 0.2
    client = tokens.JwkClient(endpoint.url)

    outcomes = await asyncio.gather(
        *(client.get_signing_key_from_jwt_async(_token(signer, "k")) for _ in range(8)), return_exceptions=True
    )

    assert all(isinstance(o, jwt.exceptions.PyJWKClientError) for o in outcomes), outcomes
    assert endpoint.asked == 1


@pytest.mark.asyncio
async def test_a_held_key_answers_while_another_fetch_is_in_flight(endpoint, signer):
    endpoint.publish(("k", signer))
    client = tokens.JwkClient(endpoint.url)
    await client.get_signing_key_from_jwt_async(_token(signer, "k"))
    assert endpoint.asked == 1

    client._asked -= tokens._KEYS_FLOOR + 1
    endpoint.delay = DELAY
    slow = asyncio.create_task(client.get_signing_key_from_jwt_async(_token(signer, "rotated")))
    await asyncio.sleep(0.2)
    assert endpoint.asked == 2, "the refetch was not in flight"

    started = time.monotonic()
    key = await client.get_signing_key_from_jwt_async(_token(signer, "k"))
    assert key.key_id == "k"
    assert time.monotonic() - started < DELAY / 2

    with pytest.raises(jwt.exceptions.PyJWKClientError):
        await slow
    assert endpoint.asked == 2


@pytest.mark.asyncio
async def test_the_fastapi_dependency_and_the_async_client_do_not_stall_the_loop(endpoint, signer, monkeypatch):
    endpoint.publish(("k", signer))
    endpoint.delay = DELAY
    configure(client_id="app-id", client_secret="s", org="hanzo")
    monkeypatch.setattr(web, "_jwks_client", tokens.JwkClient(endpoint.url))
    client = AsyncIAMClient(config=IAMConfig(server_url="https://hanzo.id", client_id="app-id", organization="hanzo"))
    client._jwks_client = tokens.JwkClient(endpoint.url)

    claims, gap = await _ticking(web._validate_token(_token(signer, "k")))
    assert claims.sub == "hanzo/z"
    assert gap < DELAY / 2

    claims, gap = await _ticking(client.validate_token(_token(signer, "k")))
    assert claims.sub == "hanzo/z"
    assert gap < DELAY / 2

    with pytest.raises(HTTPException) as refused:
        await web._validate_token(_token(signer, "k", aud="someone-else"))
    assert refused.value.status_code == 401
