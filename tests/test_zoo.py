"""Unit and local HTTP mock server tests for ``client.zoo`` and ``AsyncZoo``."""

from __future__ import annotations

import json
import time
import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Tuple
from urllib.parse import parse_qs, urlparse

import pytest

from hanzoai import Client, AsyncZoo, Fault, ZooStreamEvent, zoo


class _MockZooState:
    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []
        self.fail_auth_once: bool = False


def _start_mock_server() -> Tuple[ThreadingHTTPServer, str, _MockZooState]:
    state = _MockZooState()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, status: int, body: Any) -> None:
            raw = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("X-Request-Id", "req-py-zoo")
            self.end_headers()
            self.wfile.write(raw)

        def _handle(self, method: str) -> None:
            parsed = urlparse(self.path)
            query = {k: v[0] if len(v) == 1 else v for k, v in parse_qs(parsed.query).items()}
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw_body = self.rfile.read(length) if length > 0 else b""
            parsed_body: Any = None
            if raw_body:
                try:
                    parsed_body = json.loads(raw_body.decode("utf-8"))
                except ValueError:
                    parsed_body = raw_body.decode("utf-8", "replace")

            state.calls.append(
                {
                    "method": method,
                    "path": parsed.path,
                    "query": query,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": parsed_body,
                }
            )

            if parsed.path == "/v1/iam/oauth/token":
                tok = "tok-fresh" if state.fail_auth_once else "tok-initial"
                self._send_json(200, {"access_token": tok, "expires_in": 3600})
                return

            if state.fail_auth_once and self.headers.get("Authorization") == "Bearer tok-initial":
                self._send_json(401, {"code": "expired_token", "detail": "token expired"})
                return

            if parsed.path == "/v1/zoo/stream":
                if query.get("org") == "forbidden":
                    self._send_json(403, {"code": "forbidden", "detail": "private scope refused"})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(b": keepalive\n\n")
                self.wfile.write(
                    b'event: snapshot\ndata: {"visibility":"public","families":[{"id":"zen"}]}\n\n'
                )
                self.wfile.flush()
                frame2 = (
                    'id: 7\nevent: generation_updated\ndata: {"id":"zen7","stage":"gating","title":"Hanzo \u00d7 Zoo"}\n\n'
                ).encode("utf-8")
                split_at = frame2.index(b"\xc3") + 1
                self.wfile.write(frame2[:split_at])
                self.wfile.flush()
                time.sleep(0.01)
                self.wfile.write(frame2[split_at:])
                self.wfile.write(
                    b'id: 8\nevent: status_update\ndata: {"id":"upd_1",\ndata: "title":"12/12 BF16 gate pass"}\n\n'
                )
                self.wfile.flush()
                return

            key = f"{method} {parsed.path}"
            if key == "GET /v1/zoo/overview":
                self._send_json(
                    200,
                    {
                        "visibility": "private_included" if query.get("include_private") == "true" else "public",
                        "models": {"total": 65, "by_family": {"Zen 6": 5}},
                        "studies_total": 10,
                        "runs_total": 439,
                        "datasets_total": 62,
                        "confirmed_improvements": 9,
                        "falsifications": 2,
                        "scientific_credit": 11,
                        "satori_milestones": [{"id": "M0", "status": "in_progress"}],
                        "federated": {"mode": "spec_and_reference", "recorded_rounds": 0},
                        "memory_banks": {"total": 4, "public_count": 3},
                        "chain": {"status": "live", "zoo_chain_id": 200200},
                    },
                )
            elif key == "GET /v1/zoo/families":
                self._send_json(
                    200,
                    {
                        "visibility": "public",
                        "data": [{"id": "zen", "species": "zen", "name": "Zen", "generations": []}],
                        "total": 1,
                        "summary": {"species_total": 10, "generations_total": 24, "zen_generations_total": 7},
                    },
                )
            elif key == "GET /v1/zoo/families/zen":
                self._send_json(
                    200,
                    {
                        "visibility": "public",
                        "family": {"id": "zen", "species": "zen", "name": "Zen", "generations": [{"id": "zen7"}]},
                        "recent_runs": [],
                        "recent_updates": [],
                        "experiments_count": 4,
                    },
                )
            elif key == "GET /v1/zoo/families/zen/generations/zen7":
                self._send_json(
                    200,
                    {
                        "visibility": "public",
                        "family": "zen",
                        "species": "zen",
                        "generation": {"id": "zen7", "family": "zen", "species": "zen", "stage": "gating"},
                        "benchmarks": {},
                        "recent_runs": [],
                        "recent_updates": [],
                    },
                )
            elif key == "PUT /v1/zoo/families/zen/generations/zen7":
                self._send_json(
                    200,
                    {
                        "visibility": "private_included",
                        "family": "zen",
                        "species": "zen",
                        "generation": {
                            "id": "zen7",
                            "family": "zen",
                            "species": "zen",
                            "stage": parsed_body.get("stage", ""),
                            "owner": parsed_body.get("owner", ""),
                        },
                        "benchmarks": {},
                        "recent_runs": [],
                        "recent_updates": [],
                    },
                )
            elif key == "POST /v1/zoo/families/zen/generations/zen7/updates":
                self._send_json(
                    200,
                    {
                        "visibility": "private_included",
                        "update": {
                            "id": "upd_42",
                            "family": "zen",
                            "species": "zen",
                            "generation": "zen7",
                            "kind": parsed_body.get("kind", "note"),
                            "title": parsed_body.get("title", ""),
                            "actor": "hanzo/z",
                            "created_at": "2026-12-27T00:00:00Z",
                        },
                    },
                )
            elif key == "GET /v1/zoo/updates":
                self._send_json(
                    200,
                    {"visibility": "public", "data": [{"id": "upd_42", "family": "zen", "kind": "gate"}], "total": 1},
                )
            elif key == "GET /v1/zoo/models":
                self._send_json(
                    200,
                    {
                        "visibility": "public",
                        "data": [{"id": "zen6-27b", "name": "Zen 6 27B", "family": "Zen 6", "status": "public"}],
                        "total": 1,
                        "by_family": {"Zen 6": 1},
                    },
                )
            elif key == "GET /v1/zoo/models/zenlm%2Fzen7-35b-a3b":
                self._send_json(
                    200,
                    {
                        "visibility": "public",
                        "model": {"id": "zenlm/zen7-35b-a3b", "name": "Zen 7 35B-A3B", "family": "Zen 7"},
                    },
                )
            elif key == "GET /v1/zoo/runs":
                self._send_json(
                    200,
                    {
                        "visibility": "public",
                        "data": [{"id": "run_1", "model": "zen7", "benchmark": "mmlu", "outcome": "confirmed"}],
                        "total": 1,
                        "next_cursor": "cur_2",
                    },
                )
            elif key == "GET /v1/zoo/datasets":
                self._send_json(
                    200,
                    {"visibility": "public", "data": [{"id": "ds_1", "name": "Zen Bench", "domain": "coding"}], "total": 1},
                )
            elif key == "GET /v1/zoo/commons":
                self._send_json(
                    200,
                    {
                        "visibility": "public",
                        "data": [{"id": "art_1", "kind": "mem", "scope": "zoo.network", "name": "Skills"}],
                        "total": 1,
                        "by_kind": {"mem": 1},
                    },
                )
            elif key == "GET /v1/zoo/commons/art_1":
                self._send_json(200, {"id": "art_1", "kind": "mem", "scope": "zoo.network", "name": "Skills"})
            elif key == "GET /v1/zoo/memory-banks":
                self._send_json(
                    200,
                    {
                        "visibility": "public",
                        "data": [{"id": "mb_1", "kind": "mem_episodic", "scope": "zoo.network", "name": "Episodic"}],
                        "total": 1,
                    },
                )
            elif key == "GET /v1/zoo/memory-banks/mb_1":
                self._send_json(200, {"id": "mb_1", "kind": "mem_episodic", "scope": "zoo.network", "name": "Episodic"})
            elif key == "GET /v1/zoo/federated":
                self._send_json(
                    200,
                    {
                        "visibility": "public",
                        "mode": "spec_and_reference",
                        "specifications": [{"id": "ZIP-0410"}],
                        "rounds": [],
                        "total_rounds": 0,
                        "aggregation": {"algorithm": "trimmed_mean"},
                        "governance_url": "https://zips.zoo.ngo",
                    },
                )
            elif key == "GET /v1/zoo/chain":
                self._send_json(
                    200,
                    {
                        "status": "live",
                        "cached": True,
                        "zoo_mainnet": {"chain_id": 200200, "height": 1234, "has_quorum": True},
                        "poai_anchors": [],
                        "governance": {"zips_url": "https://zips.zoo.ngo"},
                    },
                )
            elif key == "GET /v1/zoo/health":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "subsystem": "zoo",
                        "upstreams": {
                            "research": {"status": "ready", "latency_ms": 2},
                            "models": {"status": "ready", "latency_ms": 1},
                            "chain": {"status": "ready", "latency_ms": 3},
                        },
                    },
                )
            else:
                self._send_json(404, {"code": "not_found", "detail": f"unknown {key}"})

        def do_GET(self) -> None:
            self._handle("GET")

        def do_PUT(self) -> None:
            self._handle("PUT")

        def do_POST(self) -> None:
            self._handle("POST")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}", state


def test_zoo_sync_all_18_endpoints_and_dashboard_url() -> None:
    server, base, state = _start_mock_server()
    try:
        client = Client(base=base)
        assert len(zoo.SPECIES) == 10
        assert client.zoo.dashboard_url() == f"{base}/v1/zoo/dashboard"

        ov = client.zoo.overview(org="hanzo", include_private=True)
        assert ov.visibility == "private_included"
        assert ov.models["total"] == 65
        assert state.calls[-1]["query"] == {"org": "hanzo", "include_private": "true"}

        fams = client.zoo.families(species="zen", q="ternary", org="hanzo")
        assert fams.summary.species_total == 10
        assert state.calls[-1]["query"] == {"species": "zen", "q": "ternary", "org": "hanzo"}

        fam = client.zoo.family("zen", include_private=False)
        assert fam.family.id == "zen"
        assert fam.experiments_count == 4

        gen = client.zoo.generation("zen", "zen7", org="hanzo")
        assert gen.generation.id == "zen7"

        upd_gen = client.zoo.update_generation("zen", "zen7", {"stage": "public", "owner": "zen-release"})
        assert upd_gen.generation.stage == "public"
        assert state.calls[-1]["method"] == "PUT"

        posted = client.zoo.post_update("zen", "zen7", {"kind": "gate", "title": "12/12 pass"})
        assert posted.update.id == "upd_42"
        assert state.calls[-1]["method"] == "POST"

        ups = client.zoo.updates(species="zen", generation="zen7", kind="gate", limit=10)
        assert ups.total == 1
        assert state.calls[-1]["query"] == {"species": "zen", "generation": "zen7", "kind": "gate", "limit": "10"}

        models = client.zoo.models(family="Zen 6", status="public", q="27b")
        assert models.total == 1
        assert models.by_family["Zen 6"] == 1

        model = client.zoo.model("zenlm/zen7-35b-a3b")
        assert model.model.id == "zenlm/zen7-35b-a3b"

        runs = client.zoo.runs(study="s1", system="zen7", benchmark="mmlu", limit=25, cursor="cur_1")
        assert runs.next_cursor == "cur_2"
        assert state.calls[-1]["query"]["system"] == "zen7"
        assert state.calls[-1]["query"]["model"] == "zen7"

        datasets = client.zoo.datasets(org="hanzo")
        assert datasets.total == 1

        commons = client.zoo.commons(kind="mem", scope="zoo.network", q="skills")
        assert commons.by_kind["mem"] == 1
        art = client.zoo.commons_artifact("art_1")
        assert art.id == "art_1"

        banks = client.zoo.memory_banks(kind="mem_episodic", scope="zoo.network")
        assert banks.total == 1
        bank = client.zoo.memory_bank("mb_1")
        assert bank.id == "mb_1"

        fed = client.zoo.federated(org="hanzo")
        assert fed.mode == "spec_and_reference"

        chain = client.zoo.chain()
        assert chain.zoo_mainnet is not None
        assert chain.zoo_mainnet["chain_id"] == 200200

        health = client.zoo.health()
        assert health.ok is True
        assert health.subsystem == "zoo"
        assert health.upstreams.research.status == "ready"
    finally:
        server.shutdown()
        server.server_close()


def test_zoo_sync_and_async_sse_stream_and_async_facade() -> None:
    server, base, _ = _start_mock_server()
    try:
        client = Client(base=base)

        events = list(client.zoo.stream(org="hanzo", include_private=False, species="zen"))
        assert len(events) == 3
        assert isinstance(events[0], ZooStreamEvent)
        assert events[0].event == "snapshot"
        assert events[0].data["visibility"] == "public"
        assert events[1].id == "7"
        assert events[1].event == "generation_updated"
        assert events[1].data["title"] == "Hanzo \u00d7 Zoo"
        assert events[2].id == "8"
        assert events[2].event == "status_update"
        assert events[2].data["title"] == "12/12 BF16 gate pass"

        with pytest.raises(Fault) as exc:
            list(client.zoo.stream(org="forbidden"))
        assert exc.value.status == 403
        assert exc.value.code == "forbidden"

        async def _run_async() -> None:
            azoo = AsyncZoo(client)
            assert azoo.dashboard_url() == f"{base}/v1/zoo/dashboard"
            health = await azoo.health()
            assert health.ok is True
            fams = await azoo.families(species="zen")
            assert fams.summary.species_total == 10
            streamed = [ev async for ev in azoo.stream(org="hanzo", species="zen")]
            assert [e.event for e in streamed] == ["snapshot", "generation_updated", "status_update"]

        asyncio.run(_run_async())
    finally:
        server.shutdown()
        server.server_close()


def test_zoo_authenticated_iam_bearer_and_401_refresh() -> None:
    server, base, state = _start_mock_server()
    try:
        client = Client(id="cid", secret="csec", base=base, issuer=base)
        health = client.zoo.health()
        assert health.ok is True
        assert state.calls[-1]["headers"]["authorization"] == "Bearer tok-initial"

        state.fail_auth_once = True
        ov = client.zoo.overview()
        assert ov.models["total"] == 65
        assert state.calls[-1]["headers"]["authorization"] == "Bearer tok-fresh"
    finally:
        server.shutdown()
        server.server_close()
