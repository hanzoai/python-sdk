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

import pytest
from mldsa_keys import Key

import hanzo_iam.fastapi as web
import hanzo_iam.tokens as tokens
from hanzo_iam.async_client import AsyncIAMClient
from hanzo_iam.config import IAMConfig

DELAY = 1.0
ISSUER = "https://hanzo.id"


class Endpoint:
    """A JWKS endpoint on loopback: counts requests, answers after `delay`."""

    def __init__(self):
        self.asked = 0
        self.delay = 0.0
        self.status = 200
        self.keys: list[Key] = []
        endpoint = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                endpoint.asked += 1
                time.sleep(endpoint.delay)
                body = json.dumps({"keys": [k.jwk for k in endpoint.keys]}).encode()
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

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def endpoint():
    tokens.reset_jwks_cache()
    e = Endpoint()
    yield e
    e.close()
    tokens.reset_jwks_cache()


def _claims(**overrides):
    claims = {"iss": ISSUER, "sub": "hanzo/z", "aud": "app-id", "exp": int(time.time()) + 3600}
    claims.update(overrides)
    return claims


async def _verify(endpoint, token):
    return await tokens.verify_async(token, jwks_uri=endpoint.url, issuer=ISSUER, audience="app-id")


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
async def test_the_loop_keeps_running_while_the_keys_are_fetched(endpoint):
    pq = Key("k")
    endpoint.keys = [pq]
    endpoint.delay = DELAY

    started = time.monotonic()
    result, gap = await _ticking(_verify(endpoint, pq.sign(_claims())))

    assert result.valid is True
    assert time.monotonic() - started >= DELAY, "the fetch did not take the delay, the test proves nothing"
    assert gap < DELAY / 2, f"the loop stalled for {gap:.2f}s during the fetch"


@pytest.mark.asyncio
async def test_concurrent_async_verifications_with_an_unknown_kid_fetch_once(endpoint):
    endpoint.keys = [Key("k")]
    endpoint.delay = 0.3
    stranger = Key("nobody").sign(_claims())

    results = await asyncio.gather(*(_verify(endpoint, stranger) for _ in range(8)))

    assert {r.reason for r in results} == {tokens.UNKNOWN_KEY}
    assert endpoint.asked == 1


@pytest.mark.asyncio
async def test_concurrent_async_verifications_of_a_published_kid_fetch_once(endpoint):
    pq = Key("k")
    endpoint.keys = [pq]
    endpoint.delay = 0.3

    results = await asyncio.gather(*(_verify(endpoint, pq.sign(_claims())) for _ in range(8)))

    assert all(r.valid for r in results)
    assert endpoint.asked == 1


@pytest.mark.asyncio
async def test_a_down_endpoint_is_asked_once_by_concurrent_async_verifications(endpoint):
    pq = Key("k")
    endpoint.status = 500
    endpoint.delay = 0.2

    results = await asyncio.gather(*(_verify(endpoint, pq.sign(_claims())) for _ in range(8)))

    assert {r.reason for r in results} == {tokens.JWKS_UNREACHABLE}
    assert endpoint.asked == 1


@pytest.mark.asyncio
async def test_a_held_key_answers_while_another_fetch_is_in_flight(endpoint):
    pq = Key("k")
    endpoint.keys = [pq]
    assert (await _verify(endpoint, pq.sign(_claims()))).valid is True
    assert endpoint.asked == 1

    tokens._TRIED[endpoint.url] -= tokens._KEYS_FLOOR + 1
    endpoint.delay = DELAY
    slow = asyncio.create_task(_verify(endpoint, Key("rotated").sign(_claims())))
    await asyncio.sleep(0.2)
    assert endpoint.asked == 2, "the refetch was not in flight"

    started = time.monotonic()
    assert (await _verify(endpoint, pq.sign(_claims()))).valid is True
    assert time.monotonic() - started < DELAY / 2

    assert (await slow).reason == tokens.UNKNOWN_KEY
    assert endpoint.asked == 2


@pytest.mark.asyncio
async def test_the_fastapi_dependency_and_the_async_client_do_not_stall_the_loop(monkeypatch):
    pq = Key("k")
    tokens.reset_jwks_cache()

    def slow(uri):
        time.sleep(DELAY)
        return {"keys": [pq.jwk]}

    monkeypatch.setattr(tokens, "_fetch_jwks", slow)
    web.configure(client_id="app-id", client_secret="s", org="hanzo")
    client = AsyncIAMClient(config=IAMConfig(server_url=ISSUER, client_id="app-id", organization="hanzo"))

    claims, gap = await _ticking(web._validate_token(pq.sign(_claims())))
    assert claims.sub == "hanzo/z"
    assert gap < DELAY / 2

    tokens.reset_jwks_cache()
    claims, gap = await _ticking(client.validate_token(pq.sign(_claims())))
    assert claims.sub == "hanzo/z"
    assert gap < DELAY / 2
    tokens.reset_jwks_cache()
