"""Native `hanzoai/tasks` scheduling and linked-machine (`hanzod` / `hanzo link`) orchestration.

Routes recurring research schedules, targeted durable runs (`evo`, `dgx`, `evo,dgx`),
cross-architecture fan-out, busy-aware deferral retries, and binary ZAP v2 completion streaming
through `/v1/flow/namespaces/<ns>`, `/v1/zap`, `/v1/ws`, `/v1/fleet/workers`, and `/v1/agent/targets`.
"""

from __future__ import annotations

import time
import hashlib
from typing import TYPE_CHECKING, Any, Mapping, Sequence
from urllib.parse import quote

from . import canonical
from .errors import Error, Invalid, Missing, Unavailable
from .flow_zap import (
    FLOW_WS_PATH,
    FLOW_ZAP_PATH,
    FLOW_GPU_TOPIC,
    FLOW_EVENTS_PATH,
    FLOW_EVENTS_TOPIC,
    _TERMINAL_ACTIVITY_STATES,
    wait_gpu_job,
    _describe_activity,
    _refresh_client_token,
)
from .machines import (
    _ONLINE_STATES,
    FLEET_WORKERS_PATH,
    FLOW_NAMESPACES_PATH,
    DEFAULT_JOBS_NAMESPACE,
    LinkedMachine,
    why_waiting,
    list_machines,
    parse_targets,
    annotate_waiting,
    resolve_task_queue,
    infer_machine_backends,
    _lookup_machine_status_map,
)
from .schedules import (
    DEFAULT_RETRY_POLICY,
    list_schedules,
    pause_schedule,
    create_schedule,
    delete_schedule,
    resume_schedule,
    trigger_schedule,
    describe_schedule,
    ensure_flow_namespace,
    _normalize_command_for_dedup,
)

if TYPE_CHECKING:
    from .client import Research

__all__ = [
    "DEFAULT_JOBS_NAMESPACE",
    "FLOW_NAMESPACES_PATH",
    "FLOW_ZAP_PATH",
    "FLOW_WS_PATH",
    "FLOW_EVENTS_PATH",
    "FLOW_EVENTS_TOPIC",
    "FLOW_GPU_TOPIC",
    "FLEET_WORKERS_PATH",
    "DEFAULT_RETRY_POLICY",
    "LinkedMachine",
    "infer_machine_backends",
    "parse_targets",
    "resolve_task_queue",
    "compute_dedup_key",
    "list_activities",
    "describe_activity",
    "cancel_activity",
    "find_duplicate_activities",
    "list_machines",
    "why_waiting",
    "annotate_waiting",
    "dispatch_task",
    "wait_gpu_job",
    "release_gpu_job",
    "orchestrate_across_machines",
    "ensure_flow_namespace",
    "create_schedule",
    "list_schedules",
    "describe_schedule",
    "trigger_schedule",
    "pause_schedule",
    "resume_schedule",
    "delete_schedule",
]

_FAILED_ACTIVITY_STATES = {
    "ACTIVITY_TASK_STATE_FAILED",
    "ACTIVITY_TASK_STATE_CANCELED",
    "ACTIVITY_TASK_STATE_TIMED_OUT",
}
_VOLATILE_DEDUP_KEYS = {
    "_attempt",
    "_dedup_key",
    "submitted_at",
    "created_at",
    "request_id",
    "requestId",
    "trace_id",
    "traceId",
    "client_wait_timeout_seconds",
    "nonce",
}
_MAX_IDEMPOTENT_SLOTS = 64


def _normalize_input_for_dedup(payload: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in payload.items():
        if k in _VOLATILE_DEDUP_KEYS:
            continue
        if k == "command":
            out[k] = _normalize_command_for_dedup(v)
        else:
            out[k] = v
    return out


def compute_dedup_key(
    namespace: str,
    task_queue: str,
    activity_type: str,
    payload: Mapping[str, Any],
    *,
    idempotency_key: str | None = None,
) -> str:
    """Compute a deterministic SHA-256 deduplication key for a queued task."""
    explicit = (idempotency_key or "").strip()
    if explicit:
        seed = canonical.canonicalize(
            {
                "namespace": namespace,
                "taskQueue": task_queue,
                "activityType": activity_type,
                "idempotencyKey": explicit,
            }
        )
    else:
        seed = canonical.canonicalize(
            {
                "namespace": namespace,
                "taskQueue": task_queue,
                "activityType": activity_type,
                "input": _normalize_input_for_dedup(payload),
            }
        )
    return hashlib.sha256(seed).hexdigest()


def _probe_activity_if_exists(client: Research, ns: str, job_id: str, run_id: str | None = None) -> dict[str, Any] | None:
    """O(1) direct point lookup of an activity; returns None on 404 or unsupported probe."""
    try:
        return _describe_activity(client, ns, job_id, run_id or job_id)
    except Missing:
        return None
    except Error as err:
        if getattr(err, "status", 0) in (404, 405, 501):
            return None
        raise


def describe_activity(
    client: Research,
    job_id: str,
    *,
    run_id: str | None = None,
    namespace: str = DEFAULT_JOBS_NAMESPACE,
) -> dict[str, Any]:
    """Read one activity's live status and result by ID (`GET /v1/flow/namespaces/<ns>/activities/<id>/<run_id>`)."""
    ns = (namespace or "").strip() or DEFAULT_JOBS_NAMESPACE
    aid = job_id.strip()
    if not aid:
        raise ValueError("job_id is required")
    return _describe_activity(client, ns, aid, (run_id or aid).strip())


def list_activities(
    client: Research,
    *,
    namespace: str = DEFAULT_JOBS_NAMESPACE,
    active_only: bool = False,
    target: str | None = None,
    limit: int = 50,
    max_pages: int = 200,
) -> list[dict[str, Any]]:
    """List activities in `/v1/flow/namespaces/<ns>/activities` with optional active/target filtering."""
    ns = quote((namespace or "").strip() or DEFAULT_JOBS_NAMESPACE, safe="")
    want_queue = resolve_task_queue(client, target) if (target and target.strip() and target.strip().lower() != "any") else None
    cap = max(1, int(limit))
    results: list[dict[str, Any]] = []
    cursor = ""
    seen_cursors: set[str] = set()
    for _ in range(max(1, int(max_pages))):
        q = f"?pageSize=100&cursor={quote(cursor, safe='')}" if cursor else "?pageSize=100"
        resp = client.http.get(f"{FLOW_NAMESPACES_PATH}/{ns}/activities{q}")
        if not isinstance(resp, Mapping):
            break
        rows = resp.get("activities") or resp.get("data") or []
        for raw in rows:
            if not isinstance(raw, Mapping):
                continue
            st = str(raw.get("status") or raw.get("state") or "")
            if active_only and st in _TERMINAL_ACTIVITY_STATES:
                continue
            tq = str(raw.get("taskQueue") or raw.get("task_queue") or "")
            if want_queue and tq != want_queue:
                continue
            exec_ref = raw.get("execution") if isinstance(raw.get("execution"), Mapping) else {}
            aid = str(exec_ref.get("workflowId") or raw.get("activityId") or raw.get("id") or "")
            rid = str(exec_ref.get("runId") or raw.get("runId") or aid)
            row = dict(raw)
            row.setdefault("id", aid)
            row.setdefault("activityId", aid)
            row.setdefault("runId", rid)
            if st:
                row.setdefault("status", st)
            results.append(row)
            if len(results) >= cap:
                return results
        cursor = str(resp.get("nextCursor") or resp.get("nextPageToken") or "").strip()
        if not cursor or cursor in seen_cursors:
            break
        seen_cursors.add(cursor)
    return results


def _resolve_run_id(client: Research, ns: str, job_id: str) -> str:
    """Find an active activity's run id; schedule-spawned runs carry a run id distinct from the activity id."""
    for row in list_activities(client, namespace=ns, active_only=True, limit=5000, max_pages=200):
        if row.get("id") == job_id:
            return str(row.get("runId") or job_id)
    return job_id


def cancel_activity(
    client: Research,
    job_id: str,
    *,
    run_id: str | None = None,
    reason: str = "",
    identity: str = "",
    namespace: str = DEFAULT_JOBS_NAMESPACE,
) -> dict[str, Any]:
    """Cancel a queued or running activity (`POST /v1/flow/namespaces/<ns>/activities/<id>/<run_id>/cancel`)."""
    ns = (namespace or "").strip() or DEFAULT_JOBS_NAMESPACE
    aid = job_id.strip()
    if not aid:
        raise ValueError("job_id is required")
    rid = (run_id or "").strip() or _resolve_run_id(client, ns, aid)
    path = f"{FLOW_NAMESPACES_PATH}/{quote(ns, safe='')}/activities/{quote(aid, safe='')}/{quote(rid, safe='')}/cancel"
    resp = client.http.post(path, {"reason": reason or "canceled by operator", "identity": identity})
    out = dict(resp) if isinstance(resp, Mapping) else {}
    out.setdefault("id", aid)
    out.setdefault("runId", rid)
    out["canceled"] = True
    return out


def find_duplicate_activities(
    client: Research,
    *,
    namespace: str = DEFAULT_JOBS_NAMESPACE,
    target: str | None = None,
    cancel: bool = False,
    reason: str = "duplicate of an older identical active job",
) -> dict[str, Any]:
    """Group active activities that would run the same work, keeping the oldest of each group.

    Two jobs are duplicates when they share namespace, queue, type, and normalized input
    (the same key `dispatch_task` uses). With `cancel=True` every newer copy is canceled.
    """
    ns = (namespace or "").strip() or DEFAULT_JOBS_NAMESPACE
    rows = list_activities(client, namespace=ns, active_only=True, target=target, limit=5000, max_pages=200)
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        typ = row.get("type")
        typ_name = str(typ.get("name") if isinstance(typ, Mapping) else typ or "")
        inp = row.get("input") if isinstance(row.get("input"), Mapping) else {}
        key = str(inp.get("_dedup_key") or "") or compute_dedup_key(
            ns, str(row.get("taskQueue") or ""), typ_name, inp
        )
        groups.setdefault(key, []).append(row)
    out_groups: list[dict[str, Any]] = []
    canceled: list[str] = []
    for key, members in groups.items():
        if len(members) < 2:
            continue
        members.sort(key=lambda m: (str(m.get("startTime") or ""), str(m.get("id"))))
        keep, extra = members[0], members[1:]
        out_groups.append(
            {
                "dedup_key": key,
                "keep": keep.get("id"),
                "duplicates": [m.get("id") for m in extra],
                "taskQueue": keep.get("taskQueue"),
                "command": str((keep.get("input") or {}).get("command") or "")[:160],
            }
        )
        if cancel:
            for m in extra:
                cancel_activity(
                    client,
                    str(m.get("id")),
                    run_id=str(m.get("runId") or m.get("id")),
                    reason=f"{reason} ({keep.get('id')})",
                    namespace=ns,
                )
                canceled.append(str(m.get("id")))
    return {
        "active": len(rows),
        "groups": out_groups,
        "duplicates": sum(len(g["duplicates"]) for g in out_groups),
        "canceled": canceled,
        "next_action": (
            "none"
            if not out_groups
            else ("done" if cancel else "run `hanzo-research jobs dupes --apply` to cancel the newer copies")
        ),
    }


def _format_dedup_attachment(
    existing: Mapping[str, Any],
    *,
    queue: str,
    machine_name: str,
    m_status: str,
    sched_to_close: str,
    dedup_key: str,
    dedup_reason: str,
    worker_budget_secs: int | None,
    client_wait_timeout_seconds: float | None,
) -> dict[str, Any]:
    out = dict(existing)
    exec_ref = out.get("execution") if isinstance(out.get("execution"), Mapping) else {}
    resolved_id = str(exec_ref.get("workflowId") or out.get("activityId") or out.get("id") or "")
    resolved_run = str(exec_ref.get("runId") or out.get("runId") or resolved_id)
    out["id"] = resolved_id
    out["activityId"] = resolved_id
    out["activity_id"] = resolved_id
    out["runId"] = resolved_run
    out["run_id"] = resolved_run
    out.setdefault("taskQueue", queue)
    out.setdefault("task_queue", queue)
    out.setdefault("machine", machine_name)
    out.setdefault("machine_status", m_status)
    out.setdefault("scheduleToCloseTimeout", sched_to_close)
    out["deduplicated"] = True
    out["existing"] = True
    out["dedup_key"] = dedup_key
    out["dedup_reason"] = dedup_reason
    out["worker_budget_seconds"] = worker_budget_secs
    out["client_wait_timeout_seconds"] = (
        float(client_wait_timeout_seconds) if client_wait_timeout_seconds is not None else None
    )
    if dedup_reason == "reused_completed_idempotent_result":
        out["next_action"] = (
            "idempotency key already completed — reusing cached result (pass --force-new to intentionally rerun)"
        )
    else:
        out["next_action"] = (
            "identical job is already in flight — attached to existing job (pass --wait to await completion, or --force-new to spawn a parallel copy)"
        )
    return out


def _resolve_idempotent_slot(
    client: Research,
    ns: str,
    base_id: str,
    *,
    strict_idempotent: bool,
    suffix_prefix: str,
) -> tuple[str, dict[str, Any] | None, str]:
    """Find an active/completed duplicate or the next deterministic free slot in O(1) lookups."""
    for gen in range(1, _MAX_IDEMPOTENT_SLOTS + 1):
        slot = base_id if gen == 1 else f"{base_id}-{suffix_prefix}{gen}"
        existing = _probe_activity_if_exists(client, ns, slot, slot)
        if existing is None:
            return slot, None, ""
        st = str(existing.get("status") or existing.get("state") or "")
        if st not in _TERMINAL_ACTIVITY_STATES:
            return slot, existing, "attached_to_inflight_activity"
        if strict_idempotent and st == "ACTIVITY_TASK_STATE_COMPLETED":
            return slot, existing, "reused_completed_idempotent_result"
    return f"{base_id}-{int(time.time() * 1000)}", None, ""


def dispatch_task(
    client: Research,
    payload: Mapping[str, Any],
    *,
    target: str | None = None,
    activity_type: str = "research.bench",
    when_idle_only: bool = True,
    required_backend: str | None = None,
    min_memory_gb: float | None = None,
    max_compute_seconds: int | None = None,
    client_wait_timeout_seconds: float | None = None,
    sandbox: str | None = None,
    study_id: str | None = None,
    hypothesis_id: str | None = None,
    idempotency_key: str | None = None,
    force_new: bool = False,
    dry_run: bool = False,
    job_id: str | None = None,
    run_id: str | None = None,
    namespace: str = DEFAULT_JOBS_NAMESPACE,
    retry_policy: Mapping[str, Any] | None = None,
    heartbeat_timeout: str = "60s",
    start_to_close_timeout: str | None = None,
    schedule_to_close_timeout: str | None = None,
    request_id: str | None = None,
    identity: str = "",
    machine_status_hint: str | None = None,
) -> dict[str, Any]:
    """Dispatch a durable, busy-aware, idempotent standalone activity to `hanzoai/tasks`."""
    ns = (namespace or "").strip() or DEFAULT_JOBS_NAMESPACE
    raw_target = (target or "").strip()
    is_targeted = bool(raw_target and raw_target.lower() != "any" and raw_target != DEFAULT_JOBS_NAMESPACE)
    machine_name = raw_target.removeprefix("gpu:") if is_targeted else "any"
    queue = resolve_task_queue(client, raw_target)
    act_type = (activity_type or "").strip() or "research.bench"
    sched_to_close = (schedule_to_close_timeout or "").strip() or ("72h" if is_targeted else "24h")

    if machine_status_hint:
        m_status = machine_status_hint
    elif is_targeted:
        known = _lookup_machine_status_map(client)
        m_status = known.get(machine_name.lower(), "queued_until_online")
    else:
        m_status = "online"

    enriched_input = dict(payload)
    enriched_input.setdefault("when_idle_only", bool(when_idle_only))
    enriched_input.setdefault("allow_when_busy", not bool(enriched_input["when_idle_only"]))
    if is_targeted:
        enriched_input.setdefault("target_machine", machine_name)
    if required_backend and required_backend.strip():
        enriched_input["required_backend"] = required_backend.strip().upper()
    if min_memory_gb is not None:
        enriched_input["min_memory_gb"] = float(min_memory_gb)
    if sandbox and sandbox.strip():
        enriched_input["sandbox"] = sandbox.strip()
    if study_id and study_id.strip():
        enriched_input["study_id"] = study_id.strip()
    if hypothesis_id and hypothesis_id.strip():
        enriched_input["hypothesis_id"] = hypothesis_id.strip()
    if max_compute_seconds is not None:
        if int(max_compute_seconds) <= 0:
            raise ValueError("max_compute_seconds must be > 0")
        enriched_input["max_compute_seconds"] = int(max_compute_seconds)
    raw_worker_budget = enriched_input.get("max_compute_seconds")
    worker_budget_secs = int(raw_worker_budget) if raw_worker_budget is not None else None
    if start_to_close_timeout and start_to_close_timeout.strip():
        resolved_start_to_close = start_to_close_timeout.strip()
    elif worker_budget_secs is not None:
        resolved_start_to_close = f"{max(worker_budget_secs, 60)}s"
    else:
        resolved_start_to_close = "1800s"

    explicit_idem = (idempotency_key or str(enriched_input.get("idempotency_key") or "")).strip() or None
    explicit_jid = (job_id or "").strip()
    dedup_key = compute_dedup_key(ns, queue, act_type, enriched_input, idempotency_key=explicit_idem)
    enriched_input["_dedup_key"] = dedup_key

    if force_new:
        jid = explicit_jid or f"job-{int(time.time() * 1000)}-{dedup_key[:12]}"
        rid = (run_id or "").strip() or jid
        req_id = (request_id or "").strip() or f"req-{jid}"
        if dry_run:
            return {
                "dry_run": True,
                "would_dispatch": True,
                "deduplicated": False,
                "existing": False,
                "id": jid,
                "activityId": jid,
                "runId": rid,
                "taskQueue": queue,
                "machine": machine_name,
                "machine_status": m_status,
                "dedup_key": dedup_key,
                "worker_budget_seconds": worker_budget_secs,
                "input": enriched_input,
            }
    else:
        if explicit_jid:
            base_id = explicit_jid
            strict = bool(explicit_idem)
            suffix_prefix = "r" if strict else "g"
        elif explicit_idem:
            base_id = f"idem-{dedup_key[:16]}"
            strict = True
            suffix_prefix = "r"
        else:
            base_id = f"job-{dedup_key[:16]}"
            strict = False
            suffix_prefix = "g"

        resolved_slot, existing, reason = _resolve_idempotent_slot(
            client,
            ns,
            base_id,
            strict_idempotent=strict,
            suffix_prefix=suffix_prefix,
        )
        if existing is not None:
            attached = _format_dedup_attachment(
                existing,
                queue=queue,
                machine_name=machine_name,
                m_status=m_status,
                sched_to_close=sched_to_close,
                dedup_key=dedup_key,
                dedup_reason=reason,
                worker_budget_secs=worker_budget_secs,
                client_wait_timeout_seconds=client_wait_timeout_seconds,
            )
            if dry_run:
                return {
                    "dry_run": True,
                    "would_dispatch": False,
                    "deduplicated": True,
                    "existing": True,
                    "dedup_key": dedup_key,
                    "dedup_reason": reason,
                    "id": attached["id"],
                    "runId": attached["runId"],
                    "status": attached.get("status"),
                    "taskQueue": queue,
                    "machine": machine_name,
                    "existing_job": attached,
                }
            return attached

        jid = resolved_slot
        rid = (run_id or "").strip() or jid
        req_id = (request_id or "").strip() or f"req-{jid}"
        if dry_run:
            return {
                "dry_run": True,
                "would_dispatch": True,
                "deduplicated": False,
                "existing": False,
                "id": jid,
                "activityId": jid,
                "runId": rid,
                "taskQueue": queue,
                "machine": machine_name,
                "machine_status": m_status,
                "dedup_key": dedup_key,
                "worker_budget_seconds": worker_budget_secs,
                "input": enriched_input,
            }

    body: dict[str, Any] = {
        "id": jid,
        "activityId": jid,
        "runId": rid,
        "type": act_type,
        "activityType": {"name": act_type},
        "taskQueue": queue,
        "input": enriched_input,
        "retryPolicy": dict(retry_policy or DEFAULT_RETRY_POLICY),
        "heartbeatTimeout": heartbeat_timeout,
        "startToCloseTimeout": resolved_start_to_close,
        "scheduleToCloseTimeout": sched_to_close,
        "requestId": req_id,
    }
    if identity.strip():
        body["identity"] = identity.strip()

    resp = client.http.post(f"{FLOW_NAMESPACES_PATH}/{quote(ns, safe='')}/activities", body)
    out = dict(resp) if isinstance(resp, Mapping) else {}
    exec_ref = out.get("execution") if isinstance(out.get("execution"), Mapping) else {}
    resolved_id = str(exec_ref.get("workflowId") or out.get("activityId") or out.get("id") or jid)
    resolved_run = str(exec_ref.get("runId") or out.get("runId") or rid)
    out.setdefault("id", resolved_id)
    out.setdefault("activityId", resolved_id)
    out.setdefault("activity_id", resolved_id)
    out.setdefault("runId", resolved_run)
    out.setdefault("run_id", resolved_run)
    out.setdefault("taskQueue", queue)
    out.setdefault("task_queue", queue)
    out.setdefault("machine", machine_name)
    out.setdefault("machine_status", m_status)
    out.setdefault("scheduleToCloseTimeout", sched_to_close)
    out.setdefault("requestId", req_id)
    out.setdefault("input", enriched_input)
    out.setdefault("deduplicated", False)
    out.setdefault("existing", False)
    out["dedup_key"] = dedup_key
    out["worker_budget_seconds"] = worker_budget_secs
    out["client_wait_timeout_seconds"] = (
        float(client_wait_timeout_seconds) if client_wait_timeout_seconds is not None else None
    )
    return out


def release_gpu_job(
    client: Research,
    activity_id: str,
    run_id: str | None = None,
    *,
    reason: str = "busy",
    identity: str = "",
    delay_seconds: int = 10,
    namespace: str = DEFAULT_JOBS_NAMESPACE,
) -> dict[str, Any]:
    """Release/defer a claimed activity without failing it (`POST .../activities/<id>/<run>/release`)."""
    ns = quote((namespace or "").strip() or DEFAULT_JOBS_NAMESPACE, safe="")
    aid = quote(activity_id.strip(), safe="")
    rid = quote((run_id or activity_id).strip(), safe="")
    body = {
        "reason": reason,
        "identity": identity,
        "delaySeconds": max(0, int(delay_seconds)),
    }
    resp = client.http.post(f"{FLOW_NAMESPACES_PATH}/{ns}/activities/{aid}/{rid}/release", body)
    return dict(resp) if isinstance(resp, Mapping) else {"status": "released"}


def _normalize_task_items(tasks_or_command: str | Mapping[str, Any] | Sequence[str | Mapping[str, Any]]) -> list[dict[str, Any]]:
    if isinstance(tasks_or_command, str):
        return [{"command": tasks_or_command}]
    if isinstance(tasks_or_command, Mapping):
        return [dict(tasks_or_command)]
    items: list[dict[str, Any]] = []
    for entry in tasks_or_command:
        if isinstance(entry, str):
            items.append({"command": entry})
        elif isinstance(entry, Mapping):
            items.append(dict(entry))
        else:
            raise TypeError(f"unsupported task item: {entry!r}")
    return items


def orchestrate_across_machines(
    client: Research,
    tasks_or_command: str | Mapping[str, Any] | Sequence[str | Mapping[str, Any]],
    *,
    target: str | Sequence[str] | None = None,
    pool: str | Sequence[str] | None = None,
    capability: str | None = "research.bench",
    backend: str | None = None,
    activity_type: str = "research.bench",
    fanout: bool = False,
    wait: bool = False,
    when_idle_only: bool = True,
    min_memory_gb: float | None = None,
    max_compute_seconds: int | None = None,
    sandbox: str | None = None,
    study_id: str | None = None,
    hypothesis_id: str | None = None,
    idempotency_key: str | None = None,
    force_new: bool = False,
    dry_run: bool = False,
    namespace: str = DEFAULT_JOBS_NAMESPACE,
    timeout_sec: float = 600.0,
    poll_interval_sec: float = 2.0,
) -> list[dict[str, Any]]:
    """Orchestrate research runs across linked machines (`--target evo,dgx`, `fanout`, or best-idle)."""
    items = _normalize_task_items(tasks_or_command)
    if not items:
        return []

    explicit_targets = [t for t in parse_targets(target) if t.lower() != "any"]
    dispatched: list[dict[str, Any]] = []

    eligible = parse_targets(pool)
    if pool is not None and not eligible:
        raise Invalid("provide at least one pool member")
    if not eligible and any("required_identity" in item or "required_arch" in item for item in items):
        raise Invalid("pinning weights or architecture requires a pool")
    if eligible:
        from collections import Counter

        from .placement import choose, requirements

        if explicit_targets or fanout or not when_idle_only or force_new:
            raise Invalid("a pool selects one idle worker per job, without forced retries or fanout")
        if activity_type != "research.bench":
            raise Invalid("pool placement is limited to research.bench")
        if len(items) != 1 and idempotency_key:
            raise Invalid("use a separate idempotency key per pool item")
        requests = [requirements(item, backend, min_memory_gb) for item in items]
        assigned: Counter[str] = Counter()
        for payload in requests:
            explicit_id = str(payload.pop("job_id", "") or "").strip()
            request_key = idempotency_key or str(payload.pop("idempotency_key", "") or "")
            seed = dict(payload, study=study_id, hypothesis=hypothesis_id, sandbox_mode=sandbox,
                        budget=max_compute_seconds)
            key = compute_dedup_key(namespace, "pool", activity_type, seed)
            slot = compute_dedup_key(namespace, "pool", activity_type, seed, idempotency_key=request_key)
            base = explicit_id or ("idem-" if request_key else "job-") + slot[:16]
            deadline = time.monotonic() + timeout_sec
            while True:
                _, prior, _ = _resolve_idempotent_slot(
                    client, namespace, base, strict_idempotent=bool(request_key),
                    suffix_prefix="r" if request_key else "g",
                )
                if prior is not None:
                    device = str(prior.get("taskQueue") or "").removeprefix("gpu:")
                    if not device or prior.get("input", {}).get("placement_key") != key:
                        raise Invalid("existing job has a different pool request")
                    break
                machines = list_machines(client, capability=capability or activity_type, only_online=True)
                active = list_activities(client, namespace=namespace, active_only=True, limit=10000)
                load = Counter(str(row.get("taskQueue", "")).removeprefix("gpu:") for row in active)
                try:
                    device = choose(client, machines, eligible, payload, load | assigned, key)
                    break
                except Unavailable:
                    remaining = deadline - time.monotonic()
                    if dry_run or not wait or remaining <= 0:
                        raise
                    time.sleep(min(remaining, max(1.0, poll_interval_sec)))
            payload.update(placement_device=device, placement_key=key)
            job = dispatch_task(
                client, payload, target=device, activity_type=activity_type, when_idle_only=True,
                required_backend=payload["required_backend"], min_memory_gb=payload["memory_gb"],
                max_compute_seconds=max_compute_seconds, sandbox=sandbox, study_id=study_id,
                hypothesis_id=hypothesis_id, idempotency_key=request_key, dry_run=dry_run,
                job_id=base, namespace=namespace, machine_status_hint="online",
            )
            actual = str(job["taskQueue"]).removeprefix("gpu:")
            if job.get("input", {}).get("placement_key") != key:
                raise Invalid("pool job key conflict")
            job.update(machine=actual, task_queue=job["taskQueue"])
            dispatched.append(job)
            if not job.get("deduplicated"):
                assigned[actual] += 1
    elif explicit_targets:
        status_map = _lookup_machine_status_map(client)
        for item in items:
            for t_id in explicit_targets:
                payload = dict(item)
                clean_t = t_id.removeprefix("gpu:")
                payload.setdefault("target_machine", clean_t)
                explicit_id = str(payload.pop("job_id", "") or "").strip()
                jid = (
                    f"{explicit_id}-{clean_t}"
                    if (explicit_id and len(explicit_targets) > 1)
                    else (explicit_id or None)
                )
                m_state = status_map.get(clean_t.lower(), "queued_until_online")
                dispatched.append(
                    dispatch_task(
                        client,
                        payload,
                        target=clean_t,
                        activity_type=activity_type,
                        when_idle_only=when_idle_only,
                        required_backend=backend,
                        min_memory_gb=min_memory_gb,
                        max_compute_seconds=max_compute_seconds,
                        client_wait_timeout_seconds=timeout_sec if wait else None,
                        sandbox=sandbox,
                        study_id=study_id,
                        hypothesis_id=hypothesis_id,
                        idempotency_key=idempotency_key,
                        force_new=force_new,
                        dry_run=dry_run,
                        job_id=jid,
                        namespace=namespace,
                        schedule_to_close_timeout="72h",
                        machine_status_hint=m_state,
                    )
                )
    else:
        machines = list_machines(
            client,
            only_online=True,
            capability=capability,
            backend=backend,
            exclude_busy=False,
        )
        if min_memory_gb is not None:
            machines = [m for m in machines if m.memory_gb <= 0.0 or m.memory_gb >= float(min_memory_gb)]

        if fanout:
            targets = [m.id for m in machines] if machines else ["any"]
            for item in items:
                for t_id in targets:
                    payload = dict(item)
                    if t_id != "any":
                        payload.setdefault("target_machine", t_id)
                    explicit_id = str(payload.pop("job_id", "") or "").strip()
                    jid = f"{explicit_id}-{t_id}" if (explicit_id and t_id != "any") else (explicit_id or None)
                    dispatched.append(
                        dispatch_task(
                            client,
                            payload,
                            target=t_id,
                            activity_type=activity_type,
                            when_idle_only=when_idle_only,
                            required_backend=backend,
                            min_memory_gb=min_memory_gb,
                            max_compute_seconds=max_compute_seconds,
                            client_wait_timeout_seconds=timeout_sec if wait else None,
                            sandbox=sandbox,
                            study_id=study_id,
                            hypothesis_id=hypothesis_id,
                            idempotency_key=idempotency_key,
                            force_new=force_new,
                            dry_run=dry_run,
                            job_id=jid,
                            namespace=namespace,
                            machine_status_hint="online",
                        )
                    )
        else:
            idle = sorted(
                [m for m in machines if not m.busy],
                key=lambda m: (len(m.gpus) > 0, m.memory_gb, m.cpus, m.id),
                reverse=True,
            )
            for idx, item in enumerate(items):
                payload = dict(item)
                explicit_id = str(payload.pop("job_id", "") or "").strip() or None
                chosen_target = idle[idx % len(idle)].id if idle else "any"
                if chosen_target != "any":
                    payload.setdefault("target_machine", chosen_target)
                dispatched.append(
                    dispatch_task(
                        client,
                        payload,
                        target=chosen_target,
                        activity_type=activity_type,
                        when_idle_only=when_idle_only,
                        required_backend=backend,
                        min_memory_gb=min_memory_gb,
                        max_compute_seconds=max_compute_seconds,
                        client_wait_timeout_seconds=timeout_sec if wait else None,
                        sandbox=sandbox,
                        study_id=study_id,
                        hypothesis_id=hypothesis_id,
                        idempotency_key=idempotency_key,
                        force_new=force_new,
                        dry_run=dry_run,
                        job_id=explicit_id,
                        namespace=namespace,
                        machine_status_hint="online" if chosen_target != "any" else "queued_until_online",
                    )
                )

    if not wait or dry_run:
        return dispatched

    completed: list[dict[str, Any]] = []
    for d in dispatched:
        st_existing = str(d.get("status") or d.get("state") or "")
        if d.get("deduplicated") and st_existing in _TERMINAL_ACTIVITY_STATES:
            completed.append(d)
            continue
        res = wait_gpu_job(
            client,
            str(d["id"]),
            run_id=str(d.get("runId") or d["id"]),
            namespace=namespace,
            timeout_sec=timeout_sec,
            poll_interval_sec=poll_interval_sec,
        )
        res["worker_budget_seconds"] = d.get("worker_budget_seconds")
        res["client_wait_timeout_seconds"] = float(timeout_sec)
        res["deduplicated"] = bool(d.get("deduplicated", False))
        res["existing"] = bool(d.get("existing", False))
        res["dedup_key"] = d.get("dedup_key")
        if d.get("dedup_reason"):
            res["dedup_reason"] = d["dedup_reason"]
        completed.append(res)
    return completed
