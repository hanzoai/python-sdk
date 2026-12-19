"""Tests for Science & RecursiveSI convenience extensions on ``hanzo_research``."""

from __future__ import annotations

import math
from typing import Any

from hanzo_research import Run, Missing, Research, wilson_ci95


class _StubTransport:
    def __init__(self) -> None:
        self.base = "https://api.hanzo.ai"
        self.org = "hanzo"
        self.project = "default"
        self.calls: list[tuple[str, str, Any]] = []

    def get(self, path: str, params: Any = None) -> Any:
        self.calls.append(("GET", path, params))
        if path == "/v1/compute/fleet/workers":
            return {"workers": [{"id": "w1", "name": "gpu-1", "status": "online", "capabilities": ["gpu"]}]}
        if "/activities/" in path:
            raise Missing("not found", 404)
        return {"data": []}

    def post(self, path: str, body: Any = None, *, extra_headers: Any = None) -> Any:
        self.calls.append(("POST", path, body))
        if path == "/v1/research/runs":
            return {"project": "default", "recorded": len(body["runs"]), "canonical": len(body["runs"])}
        return {"ok": True, "path": path, "body": body}


def test_record_run_with_evidence_refs():
    stub = _StubTransport()
    client = Research(transport=stub)
    run = Run(id="wsp-run-1", benchmark="rsi.code", split="P_reserved", system="generic-7b")
    batch = client.record_run(run, evidence_refs=["artifact://abc123", "evidence://ev-1"])
    assert batch.recorded == 1
    method, path, body = stub.calls[-1]
    assert method == "POST"
    assert path == "/v1/research/runs"
    assert body["runs"][0]["evidence_refs"] == ["artifact://abc123", "evidence://ev-1"]


def test_register_expected_runs():
    stub = _StubTransport()
    client = Research(transport=stub)
    resp = client.register_expected_runs("study-rsi-1", [{"benchmark": "rsi.code", "split": "P_reserved"}])
    assert resp["ok"] is True
    method, path, body = stub.calls[-1]
    assert method == "POST"
    assert path == "/v1/research/studies/study-rsi-1/expected-runs"
    assert body["study_id"] == "study-rsi-1"
    assert len(body["expected_runs"]) == 1


def test_dispatch_fleet_job_routes_to_gpu_jobs_activities():
    stub = _StubTransport()
    client = Research(transport=stub)
    resp = client.dispatch_fleet_job(
        {"command": "gen wsp diagnose"},
        target="gpu-1",
        when_idle_only=False,
        idempotency_key="fleet-idem-1",
    )
    assert resp.get("activityId") or resp.get("id")
    assert any(
        method == "POST" and path == "/v1/workflow/namespaces/gpu-jobs/activities"
        for method, path, _ in stub.calls
    )


def test_wilson_ci95_in_hanzo_research():
    ci = wilson_ci95(80, 100)
    assert math.isclose(ci["rate"], 0.80, abs_tol=1e-12)
    assert 0.70 < ci["lo"] < 0.72
    assert 0.86 < ci["hi"] < 0.88
