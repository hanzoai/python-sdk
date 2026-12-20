"""Tests for Science & RecursiveSI convenience extensions on ``hanzo_research``."""

from __future__ import annotations

import math
from typing import Any

import pytest

from hanzo_research import Missing, Research, wilson_ci95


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
        return {"ok": True, "path": path, "body": body}


CAND = "sha256:" + "a" * 64
PLAN = {"run_id": "run-cand-1", "study": "study-rsi-1", "benchmark": "rsi.code", "candidate": CAND}


def test_register_expected_runs_posts_the_plan_to_the_expected_runs_route():
    stub = _StubTransport()
    client = Research(transport=stub)
    resp = client.register_expected_runs("study-rsi-1", [PLAN, {**PLAN, "run_id": "run-cand-2", "revision": "corrected"}])
    assert resp["ok"] is True
    method, path, body = stub.calls[-1]
    assert (method, path) == ("POST", "/v1/research/expected-runs")
    assert body == {"expected_runs": [PLAN, {**PLAN, "run_id": "run-cand-2", "revision": "corrected"}]}


def test_an_expected_run_names_its_study_from_the_call():
    stub = _StubTransport()
    client = Research(transport=stub)
    row = {k: v for k, v in PLAN.items() if k != "study"}
    client.register_expected_runs("study-rsi-1", [row])
    assert stub.calls[-1][2]["expected_runs"][0]["study"] == "study-rsi-1"
    with pytest.raises(ValueError, match="study"):
        client.register_expected_runs("study-rsi-1", [{**PLAN, "study": "another"}])
    assert len(stub.calls) == 1


def test_an_expected_run_is_an_allowlist_of_plan_fields():
    from hanzo_research.client import EXPECTED_RUN_FIELDS

    assert EXPECTED_RUN_FIELDS == frozenset({"run_id", "study", "benchmark", "candidate", "revision"})
    stub = _StubTransport()
    client = Research(transport=stub)
    for revision in ("original", "corrected", "retracted"):
        assert set(PLAN) | {"revision"} == EXPECTED_RUN_FIELDS
        client.register_expected_runs("study-rsi-1", [{**PLAN, "revision": revision}])
    client.register_expected_runs("study-rsi-1", [PLAN])
    sent = len(stub.calls)
    # a measured field, a server-stamped field, a field this client has never heard of: refused
    refused = [
        "value", "score", "correct", "confidence", "metric", "p", "p_value", "ci", "passed", "delta",
        "n_observed", "n", "accuracy", "tolerance", "attempts", "split",
        "project", "planned_by", "planned_at", "status", "detail", "a_new_field_next_year",
    ]
    for key in refused:
        with pytest.raises(ValueError, match="plan"):
            client.register_expected_runs("study-rsi-1", [{**PLAN, key: 1}])
        with pytest.raises(ValueError, match="plan"):
            client.register_expected_runs("study-rsi-1", [PLAN, {**PLAN, key: "x"}])
    assert len(stub.calls) == sent, "nothing is sent once any row is refused"


def test_an_expected_run_refuses_a_nested_value_at_any_depth():
    stub = _StubTransport()
    client = Research(transport=stub)
    for bad in (
        {"benchmark": {"score": 0.9}},
        {"benchmark": ["rsi.code"]},
        {"run_id": 7},
        {"candidate": None},
        {"revision": {"nested": {"deeper": {"value": 1}}}},
    ):
        with pytest.raises(ValueError, match="plan"):
            client.register_expected_runs("study-rsi-1", [{**PLAN, **bad}])
    with pytest.raises(ValueError, match="plan"):
        client.register_expected_runs("study-rsi-1", [{**PLAN, "extra": {"a": {"b": {"score": 1}}}}])
    with pytest.raises(ValueError):
        client.register_expected_runs("study-rsi-1", ["not a row"])  # type: ignore[list-item]
    assert stub.calls == []


def test_an_expected_run_is_checked_for_its_shape_before_it_is_sent():
    stub = _StubTransport()
    client = Research(transport=stub)
    for bad, why in (
        ({"candidate": "abc"}, "candidate"),
        ({"benchmark": "study-rsi-1"}, "distinct"),
        ({"revision": "backdated"}, "revision"),
        ({"run_id": " "}, "run_id"),
    ):
        with pytest.raises(ValueError, match=why):
            client.register_expected_runs("study-rsi-1", [{**PLAN, **bad}])
    with pytest.raises(ValueError, match="study_id"):
        client.register_expected_runs("", [PLAN])
    assert stub.calls == []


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
