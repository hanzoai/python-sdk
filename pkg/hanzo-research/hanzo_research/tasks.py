"""Recurring research schedules on `hanzoai/tasks` (`/v1/flow/namespaces/<ns>/schedules`).

A run is queued through `/v1/science/runs` (:mod:`hanzo_research.science`). Science has no
schedule route, so schedules stay here.
"""

from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING, Any, Mapping, Sequence
from urllib.parse import quote

from .errors import Error, Invalid, Missing, Unavailable

if TYPE_CHECKING:
    from .client import Research

__all__ = [
    "DEFAULT_JOBS_NAMESPACE",
    "FLOW_NAMESPACES_PATH",
    "DEFAULT_RETRY_POLICY",
    "parse_targets",
    "resolve_task_queue",
    "ensure_flow_namespace",
    "create_schedule",
    "list_schedules",
    "describe_schedule",
    "trigger_schedule",
    "pause_schedule",
    "resume_schedule",
    "delete_schedule",
]

DEFAULT_JOBS_NAMESPACE = "runs"
FLOW_NAMESPACES_PATH = "/v1/flow/namespaces"
DEVICE = re.compile(r"(?:dev|src)_[0-9a-f]{32}")

DEFAULT_RETRY_POLICY: dict[str, Any] = {
    "initialInterval": "5s",
    "backoffCoefficient": 2.0,
    "maximumInterval": "60s",
    "maximumAttempts": 8,
}

def parse_targets(target: str | Sequence[str] | None) -> list[str]:
    """Parse single or comma-separated target names (e.g. `'evo,dgx'` -> `['evo', 'dgx']`)."""
    if target is None:
        return []
    if isinstance(target, str):
        return [part.strip() for part in target.split(",") if part.strip()]
    out: list[str] = []
    for item in target:
        for part in str(item).split(","):
            cleaned = part.strip()
            if cleaned:
                out.append(cleaned)
    return out


def registry(client: Any) -> list[dict[str, Any]]:
    """Personal devices need opt-in. Cloud authorizes org fleet jobs at dispatch."""
    result = client.http.get("/v1/devices", {"scope": "all"})
    if not isinstance(result, dict) or not isinstance(result.get("devices"), list):
        raise Unavailable("the linked device registry did not return a device list")
    entries = result["devices"]
    return [d for d in entries if isinstance(d, dict) and isinstance(d.get("id"), str)
            and DEVICE.fullmatch(d["id"])
            and (d.get("run_jobs") is True or (d.get("fleet") is True and d.get("kind") == "node"))
            and d.get("state") in {"online", "offline"}]


def device_for(devices: Sequence[Mapping[str, Any]], name: str) -> str:
    """Resolve an explicit id or one unambiguous Cloud device name."""
    exact = [d for d in devices if d["id"] == name]
    matches = exact or [d for d in devices if str(d.get("name", "")).casefold() == name.casefold()]
    # The desktop CLI and the fleet daemon can advertise the same hostname.
    # Only the daemon polls its node queue. An explicit device id stays exact.
    nodes = [d for d in matches if d.get("fleet") is True and d.get("kind") == "node"]
    matches = nodes or matches
    online = [d for d in matches if d["state"] == "online"]
    choices = online or matches
    if len(choices) != 1:
        raise Invalid(f"{name}: expected one linked device accepting jobs, found {len(choices)}")
    return choices[0]["id"]


def resolve_task_queue(client: Research, target: str | None) -> str:
    """Queue names use the registry's device id. Hostnames are selectors only."""
    cleaned = (target or "").strip()
    if not cleaned or cleaned.lower() == "any" or cleaned == DEFAULT_JOBS_NAMESPACE:
        return DEFAULT_JOBS_NAMESPACE
    return "gpu:" + device_for(registry(client), cleaned.removeprefix("gpu:"))


def _normalize_command(cmd: Any) -> Any:
    """Normalize cosmetic whitespace in shell commands so identical jobs share one dedup key."""
    if isinstance(cmd, str):
        lines = [line.rstrip() for line in cmd.strip().splitlines()]
        if len(lines) <= 1:
            return " ".join(cmd.strip().split())
        return "\n".join(lines).strip()
    if isinstance(cmd, list):
        return [str(part).strip() if isinstance(part, str) else part for part in cmd]
    return cmd


def ensure_flow_namespace(client: Research, namespace: str = DEFAULT_JOBS_NAMESPACE) -> None:
    """Best-effort registration of `/v1/flow/namespaces` before creating schedules."""
    ns = (namespace or "").strip() or DEFAULT_JOBS_NAMESPACE
    body = {
        "name": ns,
        "namespaceInfo": {
            "name": ns,
            "state": "NAMESPACE_STATE_REGISTERED",
            "description": "Hanzo autonomous research and GPU task queue",
        },
        "config": {"workflowExecutionRetentionTtl": "720h"},
        "isActive": True,
    }
    try:
        client.http.post(FLOW_NAMESPACES_PATH, body)
    except Exception:
        pass


def create_schedule(
    client: Research,
    schedule_id: str,
    *,
    interval: str | None = None,
    cron: str | None = None,
    target: str | Sequence[str] | None = None,
    activity_type: str = "research.tick",
    workflow_type: str | None = None,
    input_payload: Mapping[str, Any] | None = None,
    command: str | None = None,
    campaign: str | None = None,
    executor: str | None = None,
    max_compute_seconds: int | None = None,
    when_idle_only: bool = True,
    required_backend: str | None = None,
    paused: bool = False,
    note: str = "",
    namespace: str = DEFAULT_JOBS_NAMESPACE,
    retry_policy: Mapping[str, Any] | None = None,
    heartbeat_timeout: str = "60s",
    start_to_close_timeout: str = "1800s",
) -> dict[str, Any]:
    """Create durable native `hanzoai/tasks` schedule(s) (`--target evo`, `--target dgx`, or `--target evo,dgx`)."""
    sid = schedule_id.strip()
    if not sid:
        raise ValueError("schedule_id is required")
    ivl = (interval or "").strip()
    crn = (cron or "").strip()
    if not ivl and not crn:
        raise ValueError("create_schedule requires interval (e.g. '30m') and/or cron (e.g. '0 */2 * * *')")

    targets = parse_targets(target)
    if len(targets) > 1:
        created: list[dict[str, Any]] = []
        for t in targets:
            clean_t = t.removeprefix("gpu:")
            created.append(
                create_schedule(
                    client,
                    f"{sid}-{clean_t}",
                    interval=interval,
                    cron=cron,
                    target=clean_t,
                    activity_type=activity_type,
                    workflow_type=workflow_type,
                    input_payload=input_payload,
                    command=command,
                    campaign=campaign,
                    executor=executor,
                    max_compute_seconds=max_compute_seconds,
                    when_idle_only=when_idle_only,
                    required_backend=required_backend,
                    paused=paused,
                    note=note,
                    namespace=namespace,
                    retry_policy=retry_policy,
                    heartbeat_timeout=heartbeat_timeout,
                    start_to_close_timeout=start_to_close_timeout,
                )
            )
        return {
            "schedules": created,
            "scheduleIds": [str(s.get("scheduleId") or "") for s in created],
        }

    single_target = targets[0] if targets else None
    is_targeted = bool(single_target and single_target.lower() != "any" and single_target != DEFAULT_JOBS_NAMESPACE)
    ns = (namespace or "").strip() or DEFAULT_JOBS_NAMESPACE
    ensure_flow_namespace(client, ns)

    spec: dict[str, Any] = {}
    if crn:
        spec["cronString"] = [crn]
    if ivl:
        spec["interval"] = [{"interval": ivl}]

    act_input: dict[str, Any] = dict(input_payload or {})
    act_input["when_idle_only"] = bool(when_idle_only)
    if is_targeted and single_target:
        act_input.setdefault("target_machine", single_target.removeprefix("gpu:"))
    if command is not None and command.strip():
        act_input["command"] = command.strip()
    if campaign is not None and campaign.strip():
        act_input["campaign"] = campaign.strip()
    if executor is not None and executor.strip():
        act_input["executor"] = executor.strip()
    if max_compute_seconds is not None:
        act_input["max_compute_seconds"] = int(max_compute_seconds)
    if required_backend and required_backend.strip():
        act_input["required_backend"] = required_backend.strip().upper()

    action: dict[str, Any] = {
        "taskQueue": resolve_task_queue(client, single_target),
        "input": act_input,
        "retryPolicy": dict(retry_policy or DEFAULT_RETRY_POLICY),
        "heartbeatTimeout": heartbeat_timeout,
        "startToCloseTimeout": start_to_close_timeout,
        "scheduleToCloseTimeout": "72h" if is_targeted else "24h",
    }
    if workflow_type and workflow_type.strip():
        action["workflowType"] = {"name": workflow_type.strip()}
    if activity_type and activity_type.strip():
        action["activityType"] = {"name": activity_type.strip()}

    body: dict[str, Any] = {
        "scheduleId": sid,
        "namespace": ns,
        "spec": spec,
        "action": action,
        "state": {"paused": bool(paused), "note": note},
    }
    try:
        existing_sch = describe_schedule(client, sid, namespace=ns)
    except Missing:
        existing_sch = None
    except Error as err:
        if getattr(err, "status", 0) in (404, 405, 501):
            existing_sch = None
        else:
            raise
    if isinstance(existing_sch, Mapping) and existing_sch.get("scheduleId") == sid:
        ex_act = existing_sch.get("action") if isinstance(existing_sch.get("action"), Mapping) else {}
        ex_inp = ex_act.get("input") if isinstance(ex_act.get("input"), Mapping) else {}
        ex_spec = existing_sch.get("spec") if isinstance(existing_sch.get("spec"), Mapping) else {}
        ex_type = (
            ex_act.get("activityType", {}).get("name")
            if isinstance(ex_act.get("activityType"), Mapping)
            else ""
        )
        mismatches: list[str] = []
        if ex_act.get("taskQueue") != action["taskQueue"]:
            mismatches.append(f"taskQueue ({ex_act.get('taskQueue')!r} != {action['taskQueue']!r})")
        if ex_spec != spec:
            mismatches.append(f"spec ({ex_spec!r} != {spec!r})")
        if ex_type != (activity_type.strip() if activity_type else ""):
            mismatches.append(f"activityType ({ex_type!r} != {activity_type!r})")
        if _normalize_command(ex_inp.get("command")) != _normalize_command(act_input.get("command")):
            mismatches.append("command differs")
        if ex_inp.get("max_compute_seconds") != act_input.get("max_compute_seconds"):
            mismatches.append(
                f"max_compute_seconds ({ex_inp.get('max_compute_seconds')!r} != {act_input.get('max_compute_seconds')!r})"
            )
        if bool(ex_inp.get("when_idle_only", True)) != bool(act_input.get("when_idle_only", True)):
            mismatches.append("when_idle_only differs")
        if not mismatches:
            out = dict(existing_sch)
            out["deduplicated"] = True
            out["already_exists"] = True
            out["dedup_reason"] = "identical_schedule_already_exists"
            return out
        raise Invalid(
            f"schedule {sid!r} already exists in {ns!r} with different config ({', '.join(mismatches)}); "
            f"delete it first (`hanzo-research schedule delete --namespace {ns} --id {sid}`) or choose a new --id",
            409,
            "POST",
            f"{FLOW_NAMESPACES_PATH}/{ns}/schedules",
            existing_sch,
        )
    resp = client.http.post(f"{FLOW_NAMESPACES_PATH}/{quote(ns, safe='')}/schedules", body)
    out = dict(resp) if isinstance(resp, Mapping) else body
    out.setdefault("deduplicated", False)
    out.setdefault("already_exists", False)
    return out


def list_schedules(client: Research, *, namespace: str = DEFAULT_JOBS_NAMESPACE) -> list[dict[str, Any]]:
    """List schedules in `/v1/flow/namespaces/<ns>/schedules`."""
    ns = quote((namespace or "").strip() or DEFAULT_JOBS_NAMESPACE, safe="")
    resp = client.http.get(f"{FLOW_NAMESPACES_PATH}/{ns}/schedules")
    if isinstance(resp, Mapping):
        rows = resp.get("schedules") or resp.get("data") or []
        return [dict(r) for r in rows if isinstance(r, Mapping)]
    return []


def describe_schedule(client: Research, schedule_id: str, *, namespace: str = DEFAULT_JOBS_NAMESPACE) -> dict[str, Any]:
    """Describe one schedule (`GET /v1/flow/namespaces/<ns>/schedules/<id>`)."""
    ns = quote((namespace or "").strip() or DEFAULT_JOBS_NAMESPACE, safe="")
    sid = quote(schedule_id.strip(), safe="")
    resp = client.http.get(f"{FLOW_NAMESPACES_PATH}/{ns}/schedules/{sid}")
    return dict(resp) if isinstance(resp, Mapping) else {}


def trigger_schedule(
    client: Research,
    schedule_id: str,
    *,
    request_id: str = "",
    overlap_policy: str = "",
    namespace: str = DEFAULT_JOBS_NAMESPACE,
) -> dict[str, Any]:
    """Trigger an immediate schedule execution (`POST /v1/flow/namespaces/<ns>/schedules/<id>/trigger`)."""
    ns = quote((namespace or "").strip() or DEFAULT_JOBS_NAMESPACE, safe="")
    sid = quote(schedule_id.strip(), safe="")
    body: dict[str, Any] = {"requestId": request_id.strip() or f"trig-{sid}-{int(time.time() * 1000)}"}
    if overlap_policy.strip():
        body["overlapPolicy"] = overlap_policy.strip()
    resp = client.http.post(f"{FLOW_NAMESPACES_PATH}/{ns}/schedules/{sid}/trigger", body)
    return dict(resp) if isinstance(resp, Mapping) else {"status": "triggered"}


def pause_schedule(
    client: Research,
    schedule_id: str,
    *,
    note: str = "",
    namespace: str = DEFAULT_JOBS_NAMESPACE,
) -> dict[str, Any]:
    """Pause a schedule (`POST /v1/flow/namespaces/<ns>/schedules/<id>/pause`)."""
    ns = quote((namespace or "").strip() or DEFAULT_JOBS_NAMESPACE, safe="")
    sid = quote(schedule_id.strip(), safe="")
    resp = client.http.post(f"{FLOW_NAMESPACES_PATH}/{ns}/schedules/{sid}/pause", {"note": note})
    return dict(resp) if isinstance(resp, Mapping) else {"status": "paused"}


def resume_schedule(
    client: Research,
    schedule_id: str,
    *,
    namespace: str = DEFAULT_JOBS_NAMESPACE,
) -> dict[str, Any]:
    """Resume/unpause a schedule (`POST /v1/flow/namespaces/<ns>/schedules/<id>/unpause`)."""
    ns = quote((namespace or "").strip() or DEFAULT_JOBS_NAMESPACE, safe="")
    sid = quote(schedule_id.strip(), safe="")
    resp = client.http.post(f"{FLOW_NAMESPACES_PATH}/{ns}/schedules/{sid}/unpause", {})
    return dict(resp) if isinstance(resp, Mapping) else {"status": "running"}


def delete_schedule(
    client: Research,
    schedule_id: str,
    *,
    namespace: str = DEFAULT_JOBS_NAMESPACE,
) -> dict[str, Any]:
    """Delete a schedule (`DELETE /v1/flow/namespaces/<ns>/schedules/<id>`)."""
    ns = quote((namespace or "").strip() or DEFAULT_JOBS_NAMESPACE, safe="")
    sid = quote(schedule_id.strip(), safe="")
    resp = client.http.delete(f"{FLOW_NAMESPACES_PATH}/{ns}/schedules/{sid}")
    return dict(resp) if isinstance(resp, Mapping) else {"status": "deleted"}
