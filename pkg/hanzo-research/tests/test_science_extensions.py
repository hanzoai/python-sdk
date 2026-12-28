"""Tests for Science & RecursiveSI convenience extensions on ``hanzo_research``."""

from __future__ import annotations

import math
from typing import Any

from hanzo_research import Research, wilson_ci95


class _StubTransport:
    def __init__(self) -> None:
        self.base = "https://api.hanzo.ai"
        self.org = "hanzo"
        self.project = "default"
        self.calls: list[tuple[str, str, Any]] = []

    def get(self, path: str, params: Any = None) -> Any:
        self.calls.append(("GET", path, params))
        return {"data": []}

    def post(self, path: str, body: Any = None, *, extra_headers: Any = None) -> Any:
        self.calls.append(("POST", path, body))
        if path == "/v1/research/runs":
            return {"project": "default", "recorded": len(body["runs"]), "canonical": len(body["runs"])}
        return {"ok": True, "path": path, "body": body}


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


def test_wilson_ci95_in_hanzo_research():
    ci = wilson_ci95(80, 100)
    assert math.isclose(ci["rate"], 0.80, abs_tol=1e-12)
    assert 0.70 < ci["lo"] < 0.72
    assert 0.86 < ci["hi"] < 0.88
