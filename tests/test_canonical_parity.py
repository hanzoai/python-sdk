"""Unit and local HTTP mock server tests for canonical HIP-1505 & GPU Zoo/Science parity."""

from __future__ import annotations

import json
import threading
from typing import Any, Dict, List, Tuple
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

import pytest

from hanzoai import PLUGIN_KINDS, Client, GpuJob, GpuProgress, ResearchDispatchReceipt


class _MockState:
    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []


def _start_mock_server() -> Tuple[ThreadingHTTPServer, str, _MockState]:
    state = _MockState()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, status: int, body: Any) -> None:
            raw = json.dumps(body).encode("utf-8") if body is not None else b""
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("X-Request-Id", "req-py-parity")
            self.end_headers()
            if raw:
                self.wfile.write(raw)

        def _handle(self, method: str) -> None:
            parsed = urlparse(self.path)
            query = {k: v[0] if len(v) == 1 else v for k, v in parse_qs(parsed.query).items()}
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw_body = self.rfile.read(length) if length > 0 else b""
            body: Any = None
            if raw_body:
                try:
                    body = json.loads(raw_body.decode("utf-8"))
                except ValueError:
                    body = raw_body.decode("utf-8", "replace")

            state.calls.append({"method": method, "path": parsed.path, "query": query, "body": body})

            if parsed.path == "/v1/iam/oauth/token":
                return self._send_json(200, {"access_token": "tok-parity", "expires_in": 3600})

            key = f"{method} {parsed.path}"
            routes: Dict[str, Tuple[int, Any]] = {
                "GET /v1/post": (200, {"data": [{"id": "pst_1", "channel": "x", "status": "draft"}]}),
                "POST /v1/post": (201, {"id": "pst_2", "channel": "x", "status": "scheduled"}),
                "GET /v1/post/channels": (200, {"data": [{"id": "ch_1", "provider": "x"}]}),
                "GET /v1/post/pst_1": (200, {"id": "pst_1", "content": "hello"}),
                "PATCH /v1/post/pst_1": (200, {"id": "pst_1", "content": "updated"}),
                "POST /v1/post/pst_1/publish": (200, {"id": "pst_1", "status": "published"}),
                "GET /v1/post/pst_1/analytics": (200, {"id": "pst_1", "impressions": 420}),
                "DELETE /v1/post/pst_1": (200, {"deleted": True}),
                "GET /v1/plugins": (200, {"data": [{"id": "plg_1", "kind": "mcp", "name": "Docs"}], "total": 1}),
                "POST /v1/plugins": (201, {"id": "plg_1", "kind": "mcp", "name": "Docs", "enabled": True}),
                "GET /v1/plugins/plg_1": (200, {"id": "plg_1", "kind": "mcp"}),
                "GET /v1/plugins/tools": (200, {"tools": [{"name": "plg_1_search"}], "total": 1}),
                "POST /v1/plugins/plg_1/discover": (200, {"id": "plg_1", "tools": [{"name": "search"}]}),
                "POST /v1/plugins/plg_1/call": (200, {"pluginId": "plg_1", "tool": "search", "result": {"ok": True}}),
                "DELETE /v1/plugins/plg_1": (204, None),
                "GET /v1/sync": (200, {"data": [{"id": "syn_1", "kind": "drive"}]}),
                "GET /v1/sync/syn_1": (200, {"id": "syn_1", "kind": "drive"}),
                "POST /v1/sync": (200, {"id": "syn_1", "kind": "drive"}),
                "PATCH /v1/sync/syn_1": (200, {"id": "syn_1", "direction": "pull"}),
                "POST /v1/sync/syn_1/run": (202, {"queued": True, "id": "syn_1"}),
                "POST /v1/sync/webhook": (200, {"ran": 1, "skipped": 0}),
                "DELETE /v1/sync/syn_1": (204, None),
                "POST /v1/autopilot/compile": (200, {"name": "r1", "graph": {"schema": "hanzo.flow/v1", "nodes": [], "edges": []}}),
                "GET /v1/autopilot/rules": (200, {"data": [{"id": "rul_1", "name": "r1"}]}),
                "POST /v1/autopilot/rules": (201, {"id": "rul_1", "name": "r1"}),
                "GET /v1/autopilot/rules/rul_1": (200, {"id": "rul_1", "name": "r1"}),
                "DELETE /v1/autopilot/rules/rul_1": (204, None),
                "GET /v1/autopilot/flows/flw_1/compile": (200, {"schema": "hanzo.flow/v1", "nodes": [], "edges": []}),
                "GET /v1/autopilot/flows": (200, {"data": [{"id": "flw_1"}]}),
                "POST /v1/autopilot/flows/flw_1/run": (201, {"id": "run_1"}),
                "GET /v1/autopilot/runs": (200, {"data": [{"id": "run_1"}]}),
                "GET /v1/gpus": (200, {"gpus": [{"id": "dev_1:0", "backend": "cuda", "status": "idle"}]}),
                "GET /v1/gpus/dev_1%3A0": (200, {"id": "dev_1:0", "backend": "cuda", "status": "busy"}),
                "GET /v1/gpus/queue": (
                    200,
                    {
                        "queue": [
                            {
                                "id": "job_1",
                                "status": "running",
                                "gpu": "dev_1:0",
                                "worker": "dgx-spark",
                                "zoo_family": "zen7",
                                "species": "zen",
                                "study_id": "study-zen7-qat",
                                "experiment_id": "exp-01",
                                "lineage_id": "lin-zen7-v2g",
                                "progress": {"pct": 75.0, "step": 300, "total_steps": 400, "phase": "qat"},
                            }
                        ]
                    },
                ),
                "POST /v1/gpus/dev_1%3A0/run": (
                    200,
                    {"id": "job_2", "status": "queued", "gpu": "dev_1:0", "zoo_family": "zen7", "lineage_id": "lin-zen7-v2g"},
                ),
                "DELETE /v1/gpus/queue/job_2": (200, {"id": "job_2", "status": "canceled"}),
                "POST /v1/research/dispatch": (
                    200,
                    {
                        "id": "disp_1",
                        "scheduler_id": "sched_1",
                        "ledger_receipt_id": "rcpt_1",
                        "ledger_receipt_sha256": "abc123",
                        "status": "queued",
                        "zoo_family": "zen7",
                        "species": "zen",
                        "lineage_id": "lin-zen7-v2g",
                        "hypothesis_id": "hyp_1",
                    },
                ),
                "POST /v1/research/dispatch/disp_1/cancel": (200, {"id": "disp_1", "status": "cancelled"}),
            }
            if key in routes:
                st, payload = routes[key]
                return self._send_json(st, payload)
            return self._send_json(404, {"error": f"unhandled {key}"})

        def do_GET(self) -> None:
            self._handle("GET")

        def do_POST(self) -> None:
            self._handle("POST")

        def do_PATCH(self) -> None:
            self._handle("PATCH")

        def do_PUT(self) -> None:
            self._handle("PUT")

        def do_DELETE(self) -> None:
            self._handle("DELETE")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{port}", state


def test_canonical_post_plugins_sync_autopilot_and_gpus_parity() -> None:
    srv, base, state = _start_mock_server()
    try:
        c = Client(id="cid", secret="csec", base=base, issuer=base)

        # /v1/post
        assert c.post.list(status="draft", channel="x")["data"][0]["id"] == "pst_1"
        assert c.post.channels()["data"][0]["provider"] == "x"
        assert c.post.create("hello", channels=["x", "linkedin"], status="scheduled")["id"] == "pst_2"
        assert c.post.update("pst_1", content="updated")["content"] == "updated"
        assert c.post.publish("pst_1")["status"] == "published"
        assert c.post.analytics("pst_1", days=7)["impressions"] == 420
        assert c.post.delete("pst_1")["deleted"] is True

        # /v1/plugins
        assert PLUGIN_KINDS == ("native", "oauth", "key", "channel", "mcp")
        assert c.plugins.list(kind="mcp", refresh=True)["total"] == 1
        assert c.plugins.create("Docs", "mcp", endpoint="https://mcp.example.com", discover=True)["id"] == "plg_1"
        assert c.plugins.get("plg_1", refresh=True)["kind"] == "mcp"
        assert c.plugins.tools(refresh=True)["total"] == 1
        assert c.plugins.discover("plg_1")["tools"][0]["name"] == "search"
        assert c.plugins.call("plg_1", "search", {"q": "zen7"})["result"]["ok"] is True
        c.plugins.delete("plg_1")
        with pytest.raises(ValueError, match="unsupported plugin kind"):
            c.plugins.create("Bad", "invalid")

        # /v1/sync
        assert c.sync.list(refresh=True)["data"][0]["id"] == "syn_1"
        assert c.sync.get("syn_1", refresh=True)["kind"] == "drive"
        assert c.sync.create({"provider": "google-drive", "locator": "folder-1"}, kind="drive", run=True)["id"] == "syn_1"
        assert c.sync.update("syn_1", direction="pull")["direction"] == "pull"
        assert c.sync.run("syn_1")["queued"] is True
        assert (
            c.sync.webhook("drive", "google-drive", source_event_id="ev_1", idempotency_key="ik_1", payload={"a": 1})[
                "ran"
            ]
            == 1
        )
        c.sync.delete("syn_1")

        # /v1/autopilot
        assert c.autopilot.compile({"name": "r1", "if": {}, "then": []})["graph"]["schema"] == "hanzo.flow/v1"
        assert c.autopilot.create_rule({"name": "r1", "if": {}, "then": []})["id"] == "rul_1"
        assert c.autopilot.list_rules()["data"][0]["id"] == "rul_1"
        assert c.autopilot.get_rule("rul_1")["id"] == "rul_1"
        c.autopilot.delete_rule("rul_1")
        assert c.autopilot.compile_flow("flw_1")["schema"] == "hanzo.flow/v1"
        assert c.autopilot.list_flows()["data"][0]["id"] == "flw_1"
        assert c.autopilot.run_flow("flw_1")["id"] == "run_1"
        assert c.autopilot.list_runs()["data"][0]["id"] == "run_1"

        # /v1/gpus + Zoo/Science lineage & progress + /v1/research/dispatch
        assert c.gpus.list(backend="cuda", idle=True)["gpus"][0]["id"] == "dev_1:0"
        assert c.gpus.get("dev_1:0")["status"] == "busy"
        jobs = c.gpus.queue(zoo_family="Zen7", study_id="study-zen7-qat", lineage_id="lin-zen7-v2g")
        assert len(jobs) == 1
        assert isinstance(jobs[0], GpuJob)
        assert jobs[0].zoo_family == "zen7"
        assert jobs[0].lineage_id == "lin-zen7-v2g"
        assert jobs[0].experiment_id == "exp-01"
        assert jobs[0].worker == "dgx-spark"
        assert isinstance(jobs[0].progress, GpuProgress)
        assert jobs[0].progress.pct == 75.0
        assert jobs[0].progress.step == 300
        assert jobs[0].progress.total_steps == 400
        assert jobs[0].progress.phase == "qat"

        submitted = c.gpus.run(
            ["hanzo-engine", "distill"],
            gpu="dev_1:0",
            zoo_family="Zen7",
            lineage_id="lin-zen7-v2g",
            experiment_id="exp-01",
        )
        assert submitted.id == "job_2"
        assert submitted.zoo_family == "zen7"
        assert c.gpus.cancel("job_2")["status"] == "canceled"

        rcpt = c.gpus.dispatch_research(
            "bench",
            "hanzoai/cli",
            "cargo test",
            zoo_family="Zen7",
            species="Zen",
            lineage_id="lin-zen7-v2g",
            hypothesis_id="hyp_1",
        )
        assert isinstance(rcpt, ResearchDispatchReceipt)
        assert rcpt.id == "disp_1"
        assert rcpt.zoo_family == "zen7"
        assert rcpt.lineage_id == "lin-zen7-v2g"
        assert c.gpus.cancel_research("disp_1", reason="done")["status"] == "cancelled"

        # Verify query params and payloads hit canonical wire shapes
        sync_list_call = next(x for x in state.calls if x["method"] == "GET" and x["path"] == "/v1/sync")
        assert sync_list_call["query"] == {"refresh": "true"}
        gpu_q_call = next(x for x in state.calls if x["method"] == "GET" and x["path"] == "/v1/gpus/queue")
        assert gpu_q_call["query"]["zoo_family"] == "zen7"
        assert gpu_q_call["query"]["lineage_id"] == "lin-zen7-v2g"
        disp_call = next(x for x in state.calls if x["method"] == "POST" and x["path"] == "/v1/research/dispatch")
        assert disp_call["body"]["zoo_family"] == "zen7"
        assert disp_call["body"]["lineage_id"] == "lin-zen7-v2g"
    finally:
        srv.shutdown()
        srv.server_close()
