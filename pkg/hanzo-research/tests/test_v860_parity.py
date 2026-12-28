"""v8.6.0 Operation Registry & Route Parity gate for Hanzo Python SDK."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from hanzo_research import (
    DEFAULT_JOBS_NAMESPACE,
    FLEET_WORKERS_PATH,
    FLOW_EVENTS_PATH,
    FLOW_EVENTS_TOPIC,
    FLOW_GPU_TOPIC,
    FLOW_WS_PATH,
    FLOW_ZAP_PATH,
    Missing,
    Research,
    resolve_task_queue,
)
from hanzo_research.operations import (
    FORBIDDEN_LEGACY_TOKENS,
    REQUIRED_TOP_LEVEL_COMMANDS,
    verify_python_sdk_manifest,
)
from hanzo_research.placement import report
from hanzo_research.tasks import (
    FLOW_NAMESPACES_PATH,
    cancel_activity,
    create_schedule,
    delete_schedule,
    describe_activity,
    describe_schedule,
    dispatch_task,
    list_activities,
    list_machines,
    list_schedules,
    pause_schedule,
    release_gpu_job,
    resume_schedule,
    trigger_schedule,
    wait_gpu_job,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
AUDITED_PACKAGES = (
    "hanzo-research",
    "hanzo-wsp",
    "hanzo-flow",
    "hanzo-tools-repl",
    "hanzo-cli",
)


class _RecordingHttp:
    def __init__(self) -> None:
        self.base = "https://api.hanzo.ai"
        self.org = "hanzo"
        self.project = "default"
        self.calls: list[tuple[str, str]] = []

    def get(self, path: str, params: Any = None) -> Any:
        self.calls.append(("GET", path))
        if path == "/v1/devices":
            return {"devices": [{"id": "dev_" + "a" * 32, "name": "dgx", "state": "online", "run_jobs": True}]}
        if path == "/v1/fleet/workers":
            return {"workers": [{"id": "dgx", "hostname": "dgx", "status": "online"}]}
        if path == "/v1/agent/targets":
            return {"targets": []}
        if "/schedules/" in path:
            raise Missing("not found", 404)
        if "/activities/" in path and "/fleet/" not in path:
            if path.endswith("/done-1/done-1"):
                return {"id": "done-1", "status": "ACTIVITY_TASK_STATE_COMPLETED"}
            raise Missing("not found", 404)
        return {"activities": [], "schedules": []}

    def post(self, path: str, body: Any = None, *, extra_headers: Any = None) -> Any:
        self.calls.append(("POST", path))
        return {"id": "job-1", "activityId": "job-1", "runId": "job-1", "scheduleId": "s1", "status": "ok"}

    def delete(self, path: str) -> Any:
        self.calls.append(("DELETE", path))
        return {"status": "deleted"}


def test_canonical_constants_and_flat_runs_default():
    assert DEFAULT_JOBS_NAMESPACE == "runs"
    assert FLOW_NAMESPACES_PATH == "/v1/flow/namespaces"
    assert FLOW_ZAP_PATH == "/v1/zap"
    assert FLOW_WS_PATH == "/v1/ws"
    assert FLOW_EVENTS_PATH == "/v1/flow/events"
    assert FLOW_EVENTS_TOPIC == "workflow.events"
    assert FLOW_GPU_TOPIC == "workflow.gpu"
    assert FLEET_WORKERS_PATH == "/v1/fleet/workers"

    http = _RecordingHttp()
    client = Research(transport=http)
    assert resolve_task_queue(client, None) == "runs"
    assert resolve_task_queue(client, "") == "runs"
    assert resolve_task_queue(client, "any") == "runs"
    assert resolve_task_queue(client, "runs") == "runs"


def test_all_flow_and_fleet_calls_emit_only_canonical_routes():
    http = _RecordingHttp()
    client = Research(transport=http)

    list_machines(client)
    report(client, "dgx")
    dispatch_task(client, {"command": "echo ok"}, target="any")
    list_activities(client)
    describe_activity(client, "done-1")
    wait_gpu_job(client, "done-1")
    cancel_activity(client, "done-1", run_id="done-1")
    release_gpu_job(client, "done-1", run_id="done-1")
    create_schedule(client, "s1", interval="30m", command="echo tick")
    list_schedules(client)
    try:
        describe_schedule(client, "s1")
    except Missing:
        pass
    trigger_schedule(client, "s1")
    pause_schedule(client, "s1")
    resume_schedule(client, "s1")
    delete_schedule(client, "s1")

    legacy_workflow = "/v1/" + "workflow"
    legacy_queue = "gpu" + "-jobs"
    legacy_workers = "/v1/compute/fleet/" + "workers"

    paths = [path for _, path in http.calls]
    assert "/v1/fleet/workers" in paths
    assert "/v1/flow/namespaces/runs/activities" in paths
    assert "/v1/flow/namespaces/runs/schedules" in paths
    assert "/v1/flow/namespaces/fleet/activities/dgx/dgx" in paths
    for method, path in http.calls:
        assert legacy_workflow not in path, f"legacy route leaked: {method} {path}"
        assert legacy_queue not in path, f"legacy namespace leaked: {method} {path}"
        assert legacy_workers not in path, f"legacy worker route leaked: {method} {path}"


def test_zero_legacy_tokens_in_audited_packages():
    forbidden = (
        "/v1/" + "workflow",
        "gpu" + "-jobs",
        "/v1/compute/fleet/" + "workers",
    )
    leaks: list[str] = []
    for pkg in AUDITED_PACKAGES:
        pkg_dir = REPO_ROOT / "pkg" / pkg
        assert pkg_dir.is_dir(), f"missing package {pkg_dir}"
        for path in sorted(pkg_dir.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts or path.suffix not in {".py", ".md", ".toml"}:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for tok in forbidden:
                if tok in text:
                    leaks.append(f"{path.relative_to(REPO_ROOT)} contains {tok!r}")
    assert leaks == [], "\n".join(leaks)


def test_python_sdk_operation_manifest_contract_validator():
    valid_ops = [
        {
            "operationId": f"{cmd}.status",
            "module": cmd,
            "methodName": "status",
            "command": ["hanzo", cmd, "status"],
            "summary": f"Inspect {cmd}",
            "httpMethod": "GET",
            "route": "/v1/flow/status" if cmd == "run" else "/v1/fleet/workers",
            "permissions": [f"{cmd}:read"],
            "supportsLocal": False,
            "supportsCloud": True,
            "pluginCapability": cmd,
            "args": [],
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "outputSchema": {"type": "object", "additionalProperties": True},
        }
        for cmd in REQUIRED_TOP_LEVEL_COMMANDS
    ]
    manifest = {
        "schemaVersion": "1.0.0",
        "sdk": "hanzo-python",
        "cliVersion": "8.6.0",
        "operationCount": len(valid_ops),
        "operations": valid_ops,
    }
    summary = verify_python_sdk_manifest(manifest, require_canonical_top_commands=True)
    assert summary["operationCount"] == len(REQUIRED_TOP_LEVEL_COMMANDS)
    assert "/v1/flow/status" in {op["route"] for op in valid_ops}
    assert "/v1/fleet/workers" in {op["route"] for op in valid_ops}

    # Rejects every forbidden legacy token from CLI v8.6.0 parity gate.
    for token in FORBIDDEN_LEGACY_TOKENS:
        bad_ops = [dict(valid_ops[0], summary=f"leaks {token}")]
        bad_manifest = {**manifest, "operationCount": 1, "operations": bad_ops}
        with pytest.raises(ValueError, match="forbidden legacy token"):
            verify_python_sdk_manifest(bad_manifest)

    # Rejects operationCount mismatch and duplicate operationId.
    with pytest.raises(ValueError, match="operationCount"):
        verify_python_sdk_manifest({**manifest, "operationCount": len(valid_ops) + 1})
    with pytest.raises(ValueError, match="duplicate operationId"):
        verify_python_sdk_manifest({**manifest, "operationCount": 2, "operations": [valid_ops[0], valid_ops[0]]})
