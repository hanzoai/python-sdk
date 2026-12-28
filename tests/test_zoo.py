"""Unit and local HTTP/WebSocket ZAP v2 mock server tests for ``client.zoo`` and ``AsyncZoo``."""

from __future__ import annotations

import json
import time
import asyncio
import threading
from typing import Any, Dict, List, Tuple
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

import pytest

from hanzoai import Fault, Client, AsyncZoo, ZooStreamEvent, zoo
from tests._zoo_zap_mock import handle_mock_zap_ws, handle_mock_zap_http


class _MockZooState:
    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []
        self.zap_subscribes: List[Dict[str, Any]] = []
        self.ws_acks: List[int] = []
        self.fail_auth_once: bool = False


def _start_mock_server() -> Tuple[ThreadingHTTPServer, str, _MockZooState]:
    state = _MockZooState()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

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

        def _send_zap(self, raw: bytes, req_id: str = "req-py-zap") -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/x-zap")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("X-Request-Id", req_id)
            self.end_headers()
            self.wfile.write(raw)

        def _handle(self, method: str) -> None:
            parsed = urlparse(self.path)
            if method == "GET" and parsed.path == "/v1/ws" and self.headers.get("Upgrade", "").lower() == "websocket":
                handle_mock_zap_ws(self.connection, self.headers.get("Sec-WebSocket-Key", ""), state)
                return

            query = {k: v[0] if len(v) == 1 else v for k, v in parse_qs(parsed.query).items()}
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw_body = self.rfile.read(length) if length > 0 else b""

            if method == "POST" and parsed.path == "/v1/zap":
                assert self.headers.get("Content-Type") == "application/x-zap"
                raw_resp, req_id = handle_mock_zap_http(raw_body, state)
                self._send_zap(raw_resp, req_id=req_id)
                return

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
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(b": keepalive\n\n")
                self.wfile.write(b'event: snapshot\ndata: {"visibility":"public","families":[{"id":"zen"}]}\n\n')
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
                self.wfile.write(
                    b'id: 9\nevent: lease_claimed\ndata: {"family":"zen","generation":"zen7","track":"","mode":"exclusive","active":true,"holder":"agent-1","fencing_token":1}\n\n'
                )
                self.wfile.write(
                    b'id: 10\nevent: lease_renewed\ndata: {"family":"zen","generation":"zen7","track":"","mode":"exclusive","active":true,"holder":"agent-1","fencing_token":1}\n\n'
                )
                self.wfile.write(
                    b'id: 11\nevent: lease_released\ndata: {"family":"zen","generation":"zen7","track":"","mode":"exclusive","active":false,"holder":"agent-1","fencing_token":1}\n\n'
                )
                self.wfile.write(
                    b'id: 12\nevent: audit_updated\ndata: {"family":"zen","generation":"zen7","artifact_key":"ptq1_0:zenlm/zen7-mini-35b-a3b-gguf","status":"ready","sha_verified":true}\n\n'
                )
                self.wfile.write(
                    b'id: 13\nevent: audit_confirmed\ndata: {"family":"zen","generation":"zen7","artifact_key":"ptq1_0:zenlm/zen7-mini-35b-a3b-gguf","status":"confirmed","confirmed":true}\n\n'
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
                        "realtime": {
                            "protocol": "zap",
                            "endpoint": "/v1/zap",
                            "ws_endpoint": "/v1/ws",
                            "subjects": {"public": "t-hanzo-zoo.public", "private": "t-hanzo-zoo.private"},
                        },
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
            elif key == "POST /v1/zoo/families/zen/generations/zen7/claim":
                if (parsed_body or {}).get("holder") == "conflict-holder":
                    self._send_json(409, {"code": "lease_conflict", "detail": "already held by agent-1"})
                    return
                body = parsed_body or {}
                track = body.get("track", "")
                self._send_json(
                    200,
                    {
                        "visibility": "private_included",
                        "lease": {
                            "family": "zen",
                            "species": "zen",
                            "generation": "zen7",
                            "track": track,
                            "mode": "branch" if track else "exclusive",
                            "active": True,
                            "holder": body.get("holder", "hanzo/z"),
                            "work": body.get("work", ""),
                            "node": body.get("node", ""),
                            "job_id": body.get("job_id", ""),
                            "fencing_token": 7,
                            "ttl_seconds": body.get("ttl_seconds", 1800),
                        },
                    },
                )
            elif key == "POST /v1/zoo/families/zen/generations/zen7/renew":
                body = parsed_body or {}
                track = body.get("track", "")
                self._send_json(
                    200,
                    {
                        "visibility": "private_included",
                        "lease": {
                            "family": "zen",
                            "species": "zen",
                            "generation": "zen7",
                            "track": track,
                            "mode": "branch" if track else "exclusive",
                            "active": True,
                            "holder": body.get("holder", "hanzo/z"),
                            "work": body.get("work", "gate-eval"),
                            "job_id": body.get("job_id", "job-1"),
                            "fencing_token": body.get("fencing_token", 7),
                            "ttl_seconds": body.get("ttl_seconds", 3600),
                        },
                    },
                )
            elif key == "POST /v1/zoo/families/zen/generations/zen7/release":
                body = parsed_body or {}
                track = body.get("track", "")
                self._send_json(
                    200,
                    {
                        "visibility": "private_included",
                        "lease": {
                            "family": "zen",
                            "species": "zen",
                            "generation": "zen7",
                            "track": track,
                            "mode": "branch" if track else "exclusive",
                            "active": False,
                            "holder": body.get("holder", "hanzo/z"),
                            "fencing_token": body.get("fencing_token", 7),
                            "ttl_seconds": 0,
                        },
                    },
                )
            elif key == "GET /v1/zoo/release-index":
                self._send_json(
                    200,
                    {
                        "visibility": "private_included" if query.get("include_private") == "true" else "public",
                        "summary": {
                            "total_artifacts": 2,
                            "confirmed_artifacts": 1,
                            "audited_artifacts": 2,
                            "ready_artifacts": 1,
                            "stale_artifacts": 0,
                            "failing_artifacts": 0,
                            "pending_artifacts": 0,
                            "active_leases": 1,
                            "branch_tracks": 1,
                        },
                        "data": [
                            {
                                "family": "zen",
                                "family_name": "Zen",
                                "species": "zen",
                                "generation": "zen7",
                                "generation_name": "Zen 7",
                                "stage": "gating",
                                "visibility": "public",
                                "audit": {
                                    "family": "zen",
                                    "species": "zen",
                                    "generation": "zen7",
                                    "artifact_key": "ptq1_0:zenlm/zen7-mini-35b-a3b-gguf",
                                    "format": "ptq1_0",
                                    "hf_repo": "zenlm/zen7-mini-35b-a3b-GGUF",
                                    "weight_sha256": "abc123",
                                    "hf_sha256_match": True,
                                    "sha_verified": True,
                                    "gates_passed": 12,
                                    "gates_total": 12,
                                    "visibility": "public",
                                    "status": "confirmed",
                                    "confirmed": True,
                                    "checks": {
                                        "identity": {"status": "pass", "measured_sha256": "abc123"},
                                        "propaganda": {"status": "pass", "measured_sha256": "abc123"},
                                        "privacy": {"status": "pass", "measured_sha256": "abc123"},
                                        "safety": {"status": "pass", "measured_sha256": "abc123"},
                                        "benchmarks": {"status": "pass", "measured_sha256": "abc123"},
                                        "performance": {"status": "pass", "measured_sha256": "abc123"},
                                        "checksum_provenance": {"status": "pass", "measured_sha256": "abc123"},
                                    },
                                },
                                "lease": {
                                    "family": "zen",
                                    "generation": "zen7",
                                    "track": "",
                                    "mode": "exclusive",
                                    "active": True,
                                    "holder": "agent-1",
                                    "fencing_token": 7,
                                },
                                "leases": [
                                    {
                                        "family": "zen",
                                        "generation": "zen7",
                                        "track": "",
                                        "mode": "exclusive",
                                        "active": True,
                                        "holder": "agent-1",
                                        "fencing_token": 7,
                                    }
                                ],
                            }
                        ],
                        "by_lineage": [{"family": "zen", "family_name": "Zen", "species": "zen", "entries": []}],
                        "total": 1,
                    },
                )
            elif key == "POST /v1/zoo/families/zen/generations/zen7/audits":
                body = parsed_body or {}
                if body.get("format") == "pq2_0":
                    self._send_json(
                        422, {"code": "unprocessable", "detail": "forbidden 2-bit ternary pretender format"}
                    )
                    return
                self._send_json(
                    200,
                    {
                        "visibility": "private_included",
                        "audit": {
                            "family": "zen",
                            "species": "zen",
                            "generation": "zen7",
                            "artifact_key": body.get("artifact_key")
                            or f"{body.get('format')}:{str(body.get('hf_repo', '')).lower()}",
                            "format": body.get("format", ""),
                            "hf_repo": body.get("hf_repo", ""),
                            "weight_sha256": body.get("weight_sha256", ""),
                            "hf_sha256_match": bool(body.get("hf_sha256_match")),
                            "sha_verified": True,
                            "gates_passed": body.get("gates_passed", 12),
                            "gates_total": body.get("gates_total", 12),
                            "visibility": body.get("visibility", "public"),
                            "checks": body.get("checks", {}),
                            "status": "ready",
                            "confirmed": False,
                        },
                    },
                )
            elif key == "POST /v1/zoo/families/zen/generations/zen7/confirm":
                body = parsed_body or {}
                confirmed = bool(body.get("confirmed"))
                self._send_json(
                    200,
                    {
                        "visibility": "private_included",
                        "audit": {
                            "family": "zen",
                            "species": "zen",
                            "generation": "zen7",
                            "artifact_key": body.get("artifact_key", ""),
                            "format": "ptq1_0",
                            "hf_repo": "zenlm/zen7-mini-35b-a3b-GGUF",
                            "weight_sha256": body.get("weight_sha256", ""),
                            "hf_sha256_match": True,
                            "sha_verified": True,
                            "gates_passed": 12,
                            "gates_total": 12,
                            "visibility": "public",
                            "checks": {},
                            "status": "confirmed" if confirmed else "ready",
                            "confirmed": confirmed,
                            "confirmed_by": "hanzo/z",
                            "confirmed_sha256": body.get("weight_sha256", "") if confirmed else "",
                            "confirm_note": body.get("note", ""),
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
                    {
                        "visibility": "public",
                        "data": [{"id": "ds_1", "name": "Zen Bench", "domain": "coding"}],
                        "total": 1,
                    },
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


def test_reported_checks_are_distinct_from_verified_evidence() -> None:
    audit = zoo.WeightAudit.read({"reported": {"gates_passed": 12, "hf_sha256_match": True}, "status": "pending"})
    assert audit.reported and audit.reported.gates_passed == 12
    assert not audit.gates_passed and not audit.hf_sha256_match
    assert not audit.sha_verified and not audit.confirmed and not audit.evidence_digest
    from typing import get_type_hints

    assert {"evidence_digest", "confirmed", "weight_sha256"} <= get_type_hints(zoo.ConfirmAuditBody).keys()
    inputs = get_type_hints(zoo.RecordAuditBody).keys()
    assert "hf_revision" in inputs
    assert not inputs & {"sha_verified", "confirmed", "certified"}


def test_family_activity_preserves_unknown_and_idle() -> None:
    from hanzoai.zoo_types import FamilyReadiness, GlobalSpeciesSummary

    for kind in (FamilyReadiness, GlobalSpeciesSummary):
        assert kind.read({}).active_runs is None
        for value in (None, 0, 3):
            assert kind.read({"active_runs": value}).active_runs == value


def test_zoo_sync_catalog_and_dashboard_url() -> None:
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

        upd_gen = client.zoo.update_generation(
            "zen",
            "zen7",
            {"stage": "qualifying", "owner": "zen-release", "fencing_token": 7, "holder": "agent-1"},
        )
        assert upd_gen.generation.stage == "qualifying"
        assert state.calls[-1]["method"] == "PUT"
        assert state.calls[-1]["body"]["fencing_token"] == 7
        assert state.calls[-1]["body"]["holder"] == "agent-1"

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
        assert len(events) == 8
        assert isinstance(events[0], ZooStreamEvent)
        assert events[0].event == "snapshot"
        assert events[0].data["visibility"] == "public"
        assert events[1].id == "7"
        assert events[1].event == "generation_updated"
        assert events[1].data["title"] == "Hanzo \u00d7 Zoo"
        assert events[2].id == "8"
        assert events[2].event == "status_update"
        assert events[2].data["title"] == "12/12 BF16 gate pass"
        invalidations = (
            "agent_heartbeat",
            "agent_deleted",
            "publication_changed",
            "revision_saved",
            "update_posted",
            "model_updated",
            "gate_updated",
        )
        assert tuple(e.event for e in events) + invalidations == zoo.ZOO_STREAM_EVENTS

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
            assert tuple(e.event for e in streamed) + invalidations == zoo.ZOO_STREAM_EVENTS

        asyncio.run(_run_async())
    finally:
        server.shutdown()
        server.server_close()


def test_zoo_sync_and_async_zap_replay_and_ws_stream() -> None:
    server, base, state = _start_mock_server()
    try:
        client = Client(base=base)

        cfg = client.zoo.realtime_config("acme")
        assert cfg.protocol == "zap"
        assert cfg.endpoint == f"{base}/v1/zap"
        assert cfg.ws_endpoint == f"{base.replace('http://', 'ws://')}/v1/ws"
        assert cfg.subjects.public == "t-acme-zoo.public"
        assert cfg.subjects.private == "t-acme-zoo.private"

        ov = client.zoo.overview()
        assert ov.realtime is not None
        assert ov.realtime.protocol == "zap"
        assert ov.realtime.endpoint == "/v1/zap"
        assert ov.realtime.ws_endpoint == "/v1/ws"

        # 1. Binary POST /v1/zap replay (public subject, empty Cap)
        replay = client.zoo.subscribe_replay(org="hanzo", cursor=6, species="zen")
        assert replay.sub_id == 1
        assert replay.topic == "t-hanzo-zoo.public"
        assert replay.latest_seq == 14
        assert len(replay.events) == 7
        assert replay.events[0].seq == 7
        assert replay.events[0].topic == "t-hanzo-zoo.public"
        assert replay.events[0].event == "generation_updated"
        assert replay.events[0].data["title"] == "Hanzo \u00d7 Zoo"
        assert state.zap_subscribes[-1]["transport"] == "http"
        assert state.zap_subscribes[-1]["cap"] == ""
        assert state.zap_subscribes[-1]["cursor"] == 6

        # 2. Authenticated private replay attaches IAM Bearer in Cap
        authed = Client(id="cid", secret="csec", base=base, issuer=base)
        priv_replay = authed.zoo.subscribe_replay(org="hanzo", include_private=True, cursor=12)
        assert priv_replay.topic == "t-hanzo-zoo.private"
        assert len(priv_replay.events) == 2
        assert priv_replay.events[0].visibility == "private"
        assert state.zap_subscribes[-1]["cap"] == "tok-initial"

        # 3. Forbidden replay raises Fault
        with pytest.raises(Fault) as exc:
            client.zoo.subscribe_replay(org="forbidden")
        assert exc.value.status == 403
        assert exc.value.code == "forbidden"

        # 4. Sync live binary WebSocket /v1/ws stream + 0x0012 Ack verification
        events = list(client.zoo.stream_zap(org="hanzo", include_private=False, cursor=6, species="zen"))
        assert len(events) == 7
        assert isinstance(events[0], ZooStreamEvent)
        assert events[0].seq == 7
        assert events[0].topic == "t-hanzo-zoo.public"
        assert events[0].event == "generation_updated"
        assert events[0].data["title"] == "Hanzo \u00d7 Zoo"
        assert events[1].seq == 8
        assert events[1].event == "status_update"
        assert events[1].data["title"] == "12/12 BF16 gate pass"
        assert tuple(e.event for e in events) == (
            "generation_updated",
            "status_update",
            "lease_claimed",
            "lease_renewed",
            "lease_released",
            "audit_updated",
            "audit_confirmed",
        )
        assert state.ws_acks == [7, 8, 9, 10, 11, 12, 13, 14]

        with pytest.raises(Fault) as ws_exc:
            list(client.zoo.stream_zap(org="forbidden"))
        assert ws_exc.value.status == 403
        assert ws_exc.value.code == "forbidden"

        # 5. Async live binary WebSocket /v1/ws + async subscribe_replay + 401 refresh
        async def _run_async() -> None:
            azoo = AsyncZoo(client)
            assert azoo.dashboard_url() == f"{base}/v1/zoo/dashboard"
            assert azoo.realtime_config("acme").subjects.public == "t-acme-zoo.public"
            health = await azoo.health()
            assert health.ok is True
            fams = await azoo.families(species="zen")
            assert fams.summary.species_total == 10

            areplay = await azoo.subscribe_replay(org="hanzo", cursor=12)
            assert len(areplay.events) == 2

            state.ws_acks.clear()
            streamed = [ev async for ev in azoo.stream_zap(org="hanzo", cursor=6, species="zen")]
            assert len(streamed) == 7
            assert streamed[0].seq == 7
            assert state.ws_acks == [7, 8, 9, 10, 11, 12, 13, 14]

            # Authenticated async private WS stream with 401 refresh
            state.fail_auth_once = True
            priv_azoo = AsyncZoo(authed)
            priv_streamed = [ev async for ev in priv_azoo.stream_zap(org="hanzo", include_private=True, cursor=12)]
            assert len(priv_streamed) == 2
            assert state.zap_subscribes[-1]["cap"] == "tok-fresh"
            state.fail_auth_once = False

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


def test_zoo_sync_and_async_leases_and_release_audit_matrix() -> None:
    server, base, state = _start_mock_server()
    try:
        client = Client(base=base)

        # Sync lease lifecycle
        claimed = client.zoo.claim(
            "zen",
            "zen7",
            holder="agent-1",
            work="ptq1-qat",
            node="dgx-1",
            job_id="job-99",
            ttl_seconds=1800,
            track="exp/ptq1",
            org="hanzo",
        )
        assert claimed.lease.active is True
        assert claimed.lease.mode == "branch"
        assert claimed.lease.fencing_token == 7
        assert state.calls[-1]["path"] == "/v1/zoo/families/zen/generations/zen7/claim"

        with pytest.raises(Fault) as conflict:
            client.zoo.claim("zen", "zen7", {"holder": "conflict-holder"})
        assert conflict.value.status == 409
        assert conflict.value.code == "lease_conflict"

        renewed = client.zoo.renew(
            "zen",
            "zen7",
            holder="agent-1",
            fencing_token=7,
            ttl_seconds=3600,
            work="hanzo-gate-12/12",
            job_id="job-99",
            track="exp/ptq1",
            org="hanzo",
        )
        assert renewed.lease.active is True
        assert renewed.lease.ttl_seconds == 3600
        assert state.calls[-1]["body"]["fencing_token"] == 7

        released = client.zoo.release(
            "zen",
            "zen7",
            holder="agent-1",
            fencing_token=7,
            track="exp/ptq1",
            force=False,
            org="hanzo",
        )
        assert released.lease.active is False
        assert state.calls[-1]["path"] == "/v1/zoo/families/zen/generations/zen7/release"

        # Sync Release Audit Matrix
        idx = client.zoo.release_index(
            species="zen",
            family="zen",
            status="confirmed",
            confirmed=True,
            org="hanzo",
            include_private=True,
        )
        assert idx.visibility == "private_included"
        assert idx.summary.confirmed_artifacts == 1
        assert idx.data[0].audit.artifact_key == "ptq1_0:zenlm/zen7-mini-35b-a3b-gguf"
        assert idx.data[0].lease is not None
        assert idx.data[0].lease.fencing_token == 7
        assert state.calls[-1]["query"] == {
            "species": "zen",
            "family": "zen",
            "status": "confirmed",
            "confirmed": "true",
            "org": "hanzo",
            "include_private": "true",
        }

        recorded = client.zoo.record_audit(
            "zen",
            "zen7",
            {
                "org": "hanzo",
                "format": "ptq1_0",
                "hf_repo": "zenlm/zen7-mini-35b-a3b-GGUF",
                "weight_sha256": "abc123",
                "hf_sha256_match": True,
                "gates_passed": 12,
                "gates_total": 12,
                "checks": {"identity": {"status": "pass", "measured_sha256": "abc123"}},
            },
        )
        assert recorded.audit.status == "ready"
        assert recorded.audit.sha_verified is True

        with pytest.raises(Fault) as rejected:
            client.zoo.record_audit(
                "zen",
                "zen7",
                format="pq2_0",
                hf_repo="zenlm/zen7-mini-35b-a3b-GGUF",
                weight_sha256="abc123",
                checks={},
            )
        assert rejected.value.status == 422

        confirmed = client.zoo.confirm_audit(
            "zen",
            "zen7",
            org="hanzo",
            artifact_key="ptq1_0:zenlm/zen7-mini-35b-a3b-gguf",
            weight_sha256="abc123",
            confirmed=True,
            note="12/12 gate verified",
        )
        assert confirmed.audit.confirmed is True
        assert confirmed.audit.status == "confirmed"
        assert confirmed.audit.confirm_note == "12/12 gate verified"

        # Async parity for all 6 methods
        async def _run_async() -> None:
            azoo = AsyncZoo(client)
            a_claim = await azoo.claim("zen", "zen7", holder="async-agent", ttl_seconds=900)
            assert a_claim.lease.active is True
            assert a_claim.lease.mode == "exclusive"

            a_renew = await azoo.renew("zen", "zen7", holder="async-agent", fencing_token=7, ttl_seconds=1800)
            assert a_renew.lease.ttl_seconds == 1800

            a_release = await azoo.release("zen", "zen7", holder="async-agent", fencing_token=7)
            assert a_release.lease.active is False

            a_idx = await azoo.release_index(species="zen", confirmed="true")
            assert a_idx.total == 1

            a_rec = await azoo.record_audit(
                "zen",
                "zen7",
                format="ptq1_0",
                hf_repo="zenlm/zen7-mini-35b-a3b-GGUF",
                weight_sha256="abc123",
                hf_sha256_match=True,
                checks={"identity": {"status": "pass", "measured_sha256": "abc123"}},
            )
            assert a_rec.audit.sha_verified is True

            a_conf = await azoo.confirm_audit(
                "zen",
                "zen7",
                artifact_key="ptq1_0:zenlm/zen7-mini-35b-a3b-gguf",
                weight_sha256="abc123",
                confirmed=True,
                note="async sign-off",
            )
            assert a_conf.audit.confirmed is True

        asyncio.run(_run_async())
    finally:
        server.shutdown()
        server.server_close()
