"""The key fetch is bounded, and no lock is held while it is waited on.

A loopback server stands in for an issuer that redirects, streams without end,
announces a body it never sends or trickles one byte at a time. A key set is
never read from any of them, no read outlasts the deadline, and while one read
is in flight a key already held answers at once.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

import hanzo_iam.tokens as v
from mldsa_keys import Key

MIB = 1024 * 1024
URI = "https://hanzo.id/v1/iam/.well-known/jwks"


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False


class Issuer:
    """A JWKS endpoint on loopback whose behaviour the test writes as `answer(handler)`."""

    def __init__(self, answer):
        self.seen: list[str] = []
        self.stop = threading.Event()
        issuer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                issuer.seen.append(self.path)
                answer(self, issuer)

            def log_message(self, *args):
                pass

        self.server = _Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/jwks"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.stop.set()
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def issuer():
    made: list[Issuer] = []

    def make(answer) -> Issuer:
        made.append(Issuer(answer))
        return made[-1]

    yield make
    for i in made:
        i.close()


@pytest.fixture(autouse=True)
def _clean():
    v.reset_jwks_cache()
    yield
    v.reset_jwks_cache()


def _json_head(handler, length: int | None = None) -> None:
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json")
    if length is not None:
        handler.send_header("Content-Length", str(length))
    handler.end_headers()


def test_a_redirect_is_a_failed_read_and_is_never_followed(issuer):
    def answer(handler, issuer):
        if handler.path == "/elsewhere":
            _json_head(handler)
            handler.wfile.write(b'{"keys": []}')
            return
        handler.send_response(302)
        handler.send_header("Location", "/elsewhere")
        handler.end_headers()

    redirecting = issuer(answer)
    with pytest.raises(v.JwksUnreachable):
        v._fetch_jwks(redirecting.url)
    assert redirecting.seen == ["/jwks"], "the redirect target was visited"


def test_a_body_over_1_MiB_is_a_failed_read_and_the_read_stops(issuer):
    sent = [0]

    def answer(handler, issuer):
        _json_head(handler)
        chunk = b" " * 65536
        try:
            while sent[0] < 256 * MIB and not issuer.stop.is_set():
                handler.wfile.write(chunk)
                sent[0] += len(chunk)
        except OSError:
            pass

    endless = issuer(answer)
    started = time.monotonic()
    with pytest.raises(v.JwksUnreachable):
        v._fetch_jwks(endless.url)
    assert time.monotonic() - started < 5
    time.sleep(0.3)
    assert sent[0] < 128 * MIB, "the connection was not dropped at the cap"


def test_a_key_set_that_fits_is_read(issuer):
    key = Key("pq")
    padding = [{**key.jwk, "kid": f"pad-{i}"} for i in range(160)]
    body = json.dumps({"keys": [*padding, key.jwk]}).encode()
    assert 256 * 1024 < len(body) < MIB

    def answer(handler, issuer):
        _json_head(handler, len(body))
        handler.wfile.write(body)

    fits = issuer(answer)
    assert len(v._keys_of(fits.url)("pq")) == 1


def test_a_body_that_announces_more_than_1_MiB_is_refused_unread(issuer):
    def answer(handler, issuer):
        _json_head(handler, 5 * MIB)
        issuer.stop.wait(10)

    announcing = issuer(answer)
    started = time.monotonic()
    with pytest.raises(v.JwksUnreachable):
        v._fetch_jwks(announcing.url)
    assert time.monotonic() - started < 3


def test_a_body_that_trickles_is_cut_at_the_overall_deadline(issuer, monkeypatch):
    monkeypatch.setattr(v, "_FETCH_DEADLINE", 1.0)

    def answer(handler, issuer):
        _json_head(handler)
        try:
            while not issuer.stop.is_set():
                handler.wfile.write(b" ")
                handler.wfile.flush()
                time.sleep(0.2)
        except OSError:
            pass

    trickling = issuer(answer)
    started = time.monotonic()
    with pytest.raises(v.JwksUnreachable):
        v._fetch_jwks(trickling.url)
    assert time.monotonic() - started < 2.5, "the per-read timeout was the only bound"


def test_a_read_that_never_returns_is_given_up_at_the_deadline(monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(v, "_FETCH_DEADLINE", 0.5)
    monkeypatch.setattr(v, "_get", lambda uri: release.wait(10))
    started = time.monotonic()
    try:
        with pytest.raises(v.JwksUnreachable):
            v._fetch_jwks(URI)
        assert time.monotonic() - started < 2
    finally:
        release.set()


def _within(seconds: float, call):
    """`call()` run on its own thread: its result, or None when it is still running after `seconds`."""
    box: list = []
    worker = threading.Thread(target=lambda: box.append(call()), daemon=True)
    worker.start()
    worker.join(seconds)
    return box[0] if box else None


def test_a_held_key_answers_while_a_refetch_is_in_flight(monkeypatch):
    pq = Key("pq")
    gate, started, asked = threading.Event(), threading.Event(), []

    def fetch(uri):
        asked.append(uri)
        if len(asked) > 1:
            started.set()
            gate.wait(10)
        return {"keys": [pq.jwk]}

    monkeypatch.setattr(v, "_fetch_jwks", fetch)
    keys = v._keys_of(URI)
    assert len(keys("pq")) == 1

    v._TRIED[URI] -= v._KEYS_FLOOR + 1
    threading.Thread(target=keys, args=("rotated",), daemon=True).start()
    try:
        assert started.wait(5), "the refetch did not start"
        held = _within(2, lambda: keys("pq"))
        assert held is not None and len(held) == 1, "a held key waited for the fetch in flight"
        assert v._STATE.acquire(timeout=1), "the state lock is held across the network wait"
        v._STATE.release()
    finally:
        gate.set()


def test_callers_that_need_the_same_read_share_it(monkeypatch):
    pq = Key("pq")
    calls = []

    def fetch(uri):
        calls.append(uri)
        time.sleep(0.4)
        return {"keys": [pq.jwk]}

    monkeypatch.setattr(v, "_fetch_jwks", fetch)
    keys = v._keys_of(URI)
    answers: list = []
    threads = [threading.Thread(target=lambda: answers.append(keys("pq")), daemon=True) for _ in range(8)]
    started = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert len(calls) == 1
    assert [len(a) for a in answers] == [1] * 8
    assert time.monotonic() - started < 2


def test_a_classical_key_set_is_read_under_the_same_bounds(issuer):
    def answer(handler, issuer):
        handler.send_response(302)
        handler.send_header("Location", "/elsewhere")
        handler.end_headers()

    redirecting = issuer(answer)
    client = v.JwkClient(redirecting.url)
    with pytest.raises(jwt.exceptions.PyJWKClientConnectionError):
        client.get_jwk_set()
    assert redirecting.seen == ["/jwks"]


def test_a_held_classical_key_answers_while_a_refetch_is_in_flight(monkeypatch):
    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    data = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(rsa_key.public_key()))
    data.update({"kid": "k", "use": "sig", "alg": "RS256"})
    gate, started, asked = threading.Event(), threading.Event(), []

    def fetch(uri):
        asked.append(uri)
        if len(asked) > 1:
            started.set()
            gate.wait(10)
        return {"keys": [data]}

    monkeypatch.setattr(v, "_fetch_jwks", fetch)
    client = v.JwkClient(URI)
    assert client.get_signing_key("k").key_id == "k"

    client._asked -= v._KEYS_FLOOR + 1
    threading.Thread(target=lambda: _swallow(client.get_signing_key, "rotated"), daemon=True).start()
    try:
        assert started.wait(5), "the refetch did not start"
        held = _within(2, lambda: client.get_signing_key("k"))
        assert held is not None and held.key_id == "k", "a held key waited for the fetch in flight"
        assert client._one.acquire(timeout=1), "the client lock is held across the network wait"
        client._one.release()
    finally:
        gate.set()


def _swallow(call, *args):
    try:
        call(*args)
    except Exception:
        pass
