"""GET /v1/science/runs/{run_id}: a queued run, and a finished one with lineage."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from hanzoai import Client

RUNS = {
    "/v1/science/runs/run_q": {"run_id": "run_q", "state": "queued", "waiting": "busy"},
    "/v1/science/runs/run_f": {
        "run_id": "run_f",
        "state": "completed",
        "exit_code": 0,
        "memory_peak_gb": 2.5,
        "lineage": {"runId": "run_f", "benchmarkIds": ["bench_1"]},
    },
}


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def _send(self, body: object) -> None:
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        self._send(RUNS[self.path])

    def do_POST(self) -> None:  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length", "0") or "0"))
        self._send({"access_token": "tok", "expires_in": 3600})


def test_get_decodes_queued_and_finished_runs() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        client = Client(id="cid", secret="sec", base=url, issuer=url, resource=url)
        queued = client.science.runs.get("run_q")
        assert queued["state"] == "queued" and "lineage" not in queued
        done = client.science.runs.get("run_f")
        assert done["exit_code"] == 0 and done["lineage"]["benchmarkIds"] == ["bench_1"]
    finally:
        server.shutdown()
        server.server_close()
