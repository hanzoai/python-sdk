"""Shared, targeted workflow operations for the Research CLI and Python MCP."""

from __future__ import annotations

import json
import math
import re
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from .tasks import _describe_activity

if TYPE_CHECKING:
    from .client import Research


def _name(value: str, field: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.:-]*", value):
        raise ValueError(f"invalid {field}")
    return value


def jobs(client: Research, subaction: str, *, namespace: str = "gpu-jobs",
         id: str | None = None, run_id: str | None = None) -> Any:
    """Preserve the list envelope and use the actual run id for a retried activity."""
    ns = _name(namespace, "namespace")
    if subaction == "list":
        if id or run_id:
            raise ValueError("jobs list does not take id or run_id")
        return client.http.get(f"/v1/workflow/namespaces/{quote(ns, safe='')}/activities")
    if subaction != "describe" or not id:
        raise ValueError("use jobs list or jobs describe with an id")
    return _describe_activity(client, ns, _name(id, "id"), _name(run_id or id, "run_id"))


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for k, v in pairs:
        if k in data:
            raise ValueError(f"duplicate {k}")
        data[k] = v
    return data


def prepare_dispatch(
    command: str | None = None,
    *,
    body: dict[str, Any] | None = None,
    target: str | None = None,
    backend: str | None = None,
    required_backend: str | None = None,
    max_compute_seconds: int | None = None,
    when_idle_only: bool | None = None,
    allow_when_busy: bool | None = None,
    wait: bool = False,
    timeout_sec: float = 600.0,
) -> dict[str, Any]:
    """Validate the payload before any dispatch, including the legacy JSON CLI syntax."""
    if type(wait) is not bool:
        raise ValueError("wait must be boolean")
    if type(timeout_sec) not in (int, float) or not 0 < timeout_sec < math.inf:
        raise ValueError("timeout_sec must be positive and finite")
    if body is not None and not isinstance(body, dict):
        raise ValueError("body must be an object")
    payload = dict(body or {})
    if command is not None:
        if not isinstance(command, str) or not command.strip():
            raise ValueError("command must be a nonempty string")
        try:
            parsed = json.loads(command, object_pairs_hook=_unique)
        except json.JSONDecodeError:
            parsed = command
        fields = parsed if isinstance(parsed, dict) else {"command": parsed if isinstance(parsed, list) else command}
        for key, value in fields.items():
            if key in payload:
                raise ValueError(f"duplicate {key}")
            payload[key] = value
    if not payload:
        raise ValueError("command or body required")
    if "command" in payload and "script" in payload:
        raise ValueError("command and script cannot both be supplied")
    if "command" in payload:
        cmd = payload["command"]
        if not isinstance(cmd, str) or not cmd.strip():
            raise ValueError("worker requires a nonempty command string")
    if "max_cost_usd" in payload:
        cost = payload["max_cost_usd"]
        if type(cost) not in (int, float) or not 0 <= cost < math.inf:
            raise ValueError("max_cost_usd must be nonnegative and finite")
    if target is not None:
        if "target_machine" in payload and payload["target_machine"] != target:
            raise ValueError("conflicting target_machine")
        payload["target_machine"] = target
    elif "target_machine" in payload:
        raise ValueError("use an explicit target with target_machine")

    devices = []
    for key, option in (("backend", backend), ("required_backend", required_backend)):
        for value in ([payload.pop(key)] if key in payload else []) + ([option] if option is not None else []):
            if not isinstance(value, str) or not value.strip():
                raise ValueError("backend must be a nonempty string")
            devices.append(value.strip().upper())
    if len(set(devices)) > 1:
        raise ValueError("conflicting backend and required_backend")
    if devices:
        payload["required_backend"] = devices[0]

    idle = []
    for key, option in (("when_idle_only", when_idle_only), ("allow_when_busy", allow_when_busy)):
        for value in ([payload.pop(key)] if key in payload else []) + ([option] if option is not None else []):
            if type(value) is not bool:
                raise ValueError(f"{key} must be boolean")
            idle.append(value if key == "when_idle_only" else not value)
    if len(set(idle)) > 1:
        raise ValueError("conflicting when_idle_only and allow_when_busy")
    payload["when_idle_only"] = idle[0] if idle else True
    payload["allow_when_busy"] = not payload["when_idle_only"]

    caps = [payload["max_compute_seconds"]] if "max_compute_seconds" in payload else []
    if max_compute_seconds is not None:
        caps.append(max_compute_seconds)
    if any(type(n) is not int or not 1 <= n <= 86_400 for n in caps):
        raise ValueError("max_compute_seconds must be an integer in 1..86400")
    if len(set(caps)) > 1:
        raise ValueError("conflicting max_compute_seconds")
    if caps:
        payload["max_compute_seconds"] = caps[0]
    return payload


def dispatch(
    client: Research,
    *,
    target: str,
    namespace: str = "gpu-jobs",
    activity_type: str = "research.bench",
    request_id: str | None = None,
    wait: bool = False,
    timeout_sec: float = 600.0,
    min_memory_gb: float | None = None,
    **options: Any,
) -> dict[str, Any]:
    """Submit one activity to an explicit worker. Waiting never changes the worker's budget."""
    machine = _name(target, "target").removeprefix("gpu:")
    if not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", machine) or machine.lower() in {"any", "gpu-jobs", "shared"}:
        raise ValueError("dispatch requires a single worker target")
    _name(namespace, "namespace")
    if request_id is not None:
        _name(request_id, "request_id")
    payload = prepare_dispatch(target=machine, wait=wait, timeout_sec=timeout_sec, **options)
    if activity_type in ("research.bench", "research.tick"):
        value = payload.get("command", payload.get("script"))
        campaign = payload.get("campaign") if activity_type == "research.tick" else None
        if not ((isinstance(value, str) and value.strip())
                or (value is None and isinstance(campaign, str) and campaign.strip())):
            raise ValueError("a research command or a tick campaign is required")
    if activity_type in ("research.bench", "research.tick") and not payload["when_idle_only"]:
        raise ValueError("only idle dispatch is supported")
    if "min_memory_gb" in payload or min_memory_gb is not None:
        existing = payload.get("min_memory_gb", min_memory_gb)
        if min_memory_gb is None:
            min_memory_gb = existing
        for mem in (existing, min_memory_gb):
            if type(mem) not in (int, float) or not 0 < mem < math.inf:
                raise ValueError("invalid min_memory_gb")
        if existing != min_memory_gb:
            raise ValueError("conflicting memory")
    budget = payload.get("max_compute_seconds")
    job = client.dispatch_task(
        payload, target=machine, namespace=namespace, activity_type=activity_type,
        required_backend=payload.get("required_backend"), when_idle_only=payload["when_idle_only"],
        min_memory_gb=min_memory_gb, request_id=request_id,
        start_to_close_timeout=f"{max(budget, 60)}s" if budget is not None else "1800s",
    )
    if not wait:
        # The worker's current presence is read separately with machines.
        job.pop("machine_status", None)
    if wait:
        job = client.wait_gpu_job(
            str(job["id"]), run_id=str(job.get("runId") or job.get("run_id") or job["id"]),
            namespace=namespace, timeout_sec=timeout_sec,
        )
    return {**job, "worker_budget_seconds": budget, "client_wait_timeout_seconds": timeout_sec if wait else None}


def managed_action(client: Research, *, action: str, **params: Any) -> Any:
    """Use the SDK for managed reads and queue submissions. Never launch a local command."""
    namespace = _name(params.get("namespace", "gpu-jobs"), "namespace")
    subaction = params.get("subaction", "list")
    job_id = params.get("id")
    run_id = params.get("run_id")
    if action == "jobs":
        return jobs(client, subaction, namespace=namespace, id=job_id, run_id=run_id)
    if action == "schedule":
        if run_id:
            raise ValueError("run_id is only supported for jobs describe")
        if subaction == "list" and not job_id:
            return client.list_schedules(namespace=namespace)
        if subaction == "describe" and job_id:
            return client.describe_schedule(_name(job_id, "id"), namespace=namespace)
        raise ValueError("use schedule list or schedule describe with an id")
    if action == "machines":
        offline, idle = params.get("include_offline", False), params.get("exclude_busy", False)
        if type(offline) is not bool or type(idle) is not bool:
            raise ValueError("include_offline and exclude_busy must be boolean")
        backend, required = params.get("backend"), params.get("required_backend")
        if backend and required and backend.strip().upper() != required.strip().upper():
            raise ValueError("conflicting backend and required_backend")
        return [
            m.dump() for m in client.list_machines(
                only_online=not offline, capability=params.get("capability"),
                backend=backend or required, exclude_busy=idle,
            )
        ]
    if action != "dispatch":
        raise ValueError("unknown managed action")
    activity_type = params.get("activity_type", "research.bench")
    if activity_type not in ("research.bench", "research.tick"):
        raise ValueError("only research.bench and research.tick may be dispatched")
    if any(params.get(k) is not None for k in (
        "max_cost_usd", "budget_micro_usd", "timeout_seconds", "kind", "repo", "ref", "idempotency_key",
    )):
        raise ValueError("do not mix dispatch modes")
    if params.get("body") is not None and not isinstance(params["body"], dict):
        raise ValueError("body must be an object")
    body = dict(params.get("body") or {})
    for key in ("study_id", "benchmark", "candidate_id", "project", "sync_cloud"):
        if params.get(key) is not None:
            if body.get(key, params[key]) != params[key]:
                raise ValueError(f"conflicting {key}")
            body[key] = params[key]
    if params.get("fanout"):
        raise ValueError("MCP dispatch requires a single worker")
    if params.get("payload") is not None or job_id or run_id:
        raise ValueError("dispatch takes command/body and request_id, not payload, id or run_id")
    return dispatch(
        client, target=params.get("target", ""), namespace=namespace, activity_type=activity_type,
        request_id=params.get("request_id"), command=params.get("command"), body=body,
        min_memory_gb=params.get("min_memory_gb"),
        when_idle_only=params.get("when_idle_only"), allow_when_busy=params.get("allow_when_busy"),
        backend=params.get("backend"), required_backend=params.get("required_backend"),
        max_compute_seconds=params.get("max_compute_seconds"), wait=params.get("wait", False),
        timeout_sec=params.get("timeout_sec", 600.0),
    )
