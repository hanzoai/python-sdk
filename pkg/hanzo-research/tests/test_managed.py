"""Managed queue client contracts without a live worker."""

import json

import pytest

from hanzo_research import Research
from hanzo_research.cli import main
from hanzo_research.managed import managed_action


class Transport:
    def __init__(self):
        self.calls = []

    def get(self, path):
        self.calls.append(("GET", path))
        if path.endswith("/activities"):
            return {"activities": [{"id": "a1"}], "next": "p2"}
        if path.endswith("/schedules"):
            return {"schedules": [{"id": "s1"}]}
        if "/activities/" in path:
            return {"status": "ACTIVITY_TASK_STATE_COMPLETED"}
        return {}

    def post(self, path, body):
        self.calls.append(("POST", path, body))
        return {"execution": {"workflowId": "a1", "runId": "attempt-2"}}


@pytest.fixture
def client(monkeypatch):
    r = Research(transport=Transport(), repo=".")
    monkeypatch.setattr("hanzo_research.cli.Research", lambda **_: r)
    monkeypatch.setattr("hanzo_research.tasks._lookup_machine_status_map", lambda _: {})
    return r


def test_managed_reads(client, capsys):
    assert main(["jobs", "list", "--namespace", "other"]) == 0
    assert json.loads(capsys.readouterr().out)["next"] == "p2"
    assert client.http.calls[-1] == ("GET", "/v1/workflow/namespaces/other/activities")
    assert main(["jobs", "describe", "--id", "a1", "--run-id", "retry:2"]) == 0
    assert client.http.calls[-1][1].endswith("/activities/a1/retry%3A2")
    assert managed_action(client, action="schedule", subaction="list") == [{"id": "s1"}]
    managed_action(client, action="schedule", subaction="describe", id="s1")
    assert client.http.calls[-1][1].endswith("/schedules/s1")
    managed_action(client, action="jobs", subaction="describe", id="a1")
    assert client.http.calls[-1][1].endswith("/activities/a1/a1")


def test_cli_wait_and_compute_are_independent(client, capsys):
    assert main([
        "dispatch", "--target", "dgx", "--command", '{"command":"benchmark","sandbox":"workspace"}',
        "--wait", "--timeout-sec", "5", "--max-compute-seconds", "3600",
        "--request-id", "science-1", "--backend", "cuda",
    ]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["worker_budget_seconds"] == 3600
    assert result["client_wait_timeout_seconds"] == 5
    post, get = client.http.calls
    assert post[:2] == ("POST", "/v1/workflow/namespaces/gpu-jobs/activities")
    assert post[2]["taskQueue"] == "gpu:dgx"
    assert post[2]["requestId"] == "science-1"
    assert post[2]["startToCloseTimeout"] == "3600s"
    assert post[2]["input"]["max_compute_seconds"] == 3600
    assert post[2]["input"]["required_backend"] == "CUDA"
    assert post[2]["input"]["sandbox"] == "workspace"
    assert "timeout_sec" not in post[2]["input"]
    assert get[1].endswith("/activities/a1/attempt-2")


def test_cli_and_mcp_submit_the_same_request(client, capsys):
    assert main(["dispatch", "--target", "dgx", "--command", "bench", "--backend", "cuda",
                 "--max-compute-seconds", "900", "--timeout-sec", "5"]) == 0
    cli = json.loads(capsys.readouterr().out)
    mcp = managed_action(client, action="dispatch", target="dgx", command="bench",
                         backend="CUDA", max_compute_seconds=900, timeout_sec=12)
    first, second = (dict(call[2]) for call in client.http.calls)
    for key in ("id", "activityId", "runId"):
        first.pop(key)
        second.pop(key)
    assert first == second
    assert cli["requestId"] == mcp["requestId"]
    assert cli["client_wait_timeout_seconds"] is mcp["client_wait_timeout_seconds"] is None
    assert cli["worker_budget_seconds"] == mcp["worker_budget_seconds"] == 900


def test_managed_tick_preserves_body_and_no_wait(client):
    body = {"campaign": "ab", "max_cost_usd": 0, "when_idle_only": True}
    out = managed_action(client, action="dispatch", activity_type="research.tick",
                         body=body, target="gpu:dgx", required_backend="cuda")
    assert out["client_wait_timeout_seconds"] is None
    assert out["input"]["max_cost_usd"] == 0
    assert out["input"]["required_backend"] == "CUDA"
    assert out["input"]["allow_when_busy"] is False
    assert "target_machine" not in body
    assert client.http.calls[0][2]["type"] == "research.tick"


@pytest.mark.parametrize("overrides", [
    {"target": "any"}, {"target": "dgx,ra"}, {"target": "gpu:.."},
    {"body": {"allow_when_busy": True}}, {"body": {"when_idle_only": False}},
    {"kind": "test"}, {"timeout_seconds": 59}, {"min_memory_gb": -1},
    {"activity_type": "hanzod.run"}, {"body": {"command": "other"}},
    {"command": None, "body": {"sandbox": "workspace"}}, {"fanout": True},
    {"body": {"script": "other"}}, {"body": {"target_machine": "ra"}},
    {"backend": "cuda", "body": {"required_backend": "metal"}},
    {"body": {"allow_when_busy": "false"}}, {"wait": "false"},
    {"when_idle_only": True, "allow_when_busy": True},
    {"body": {"max_compute_seconds": 9}, "max_compute_seconds": 12},
    {"max_compute_seconds": False}, {"max_compute_seconds": 0},
    {"max_compute_seconds": 86401}, {"timeout_sec": float("nan")},
    {"command": '{"command":"x","command":"y"}'}, {"body": {"max_cost_usd": False}},
])
def test_refuse_inconsistent_jobs_before_network(client, overrides):
    with pytest.raises(ValueError):
        managed_action(client, action="dispatch", **({"target": "dgx", "command": "bench"} | overrides))
    assert client.http.calls == []
