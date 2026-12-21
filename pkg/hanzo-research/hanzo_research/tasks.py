"""Native `hanzoai/tasks` scheduling and linked-machine (`hanzod` / `hanzo link`) orchestration.

Routes recurring research schedules, targeted durable runs (`evo`, `dgx`, `evo,dgx`),
cross-architecture fan-out, busy-aware deferral retries, and SSE completion streaming through
`/v1/flow/namespaces/<ns>`, `/v1/flow/events`, `/v1/fleet/workers`, and `/v1/agent/targets`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import re
import time
from typing import TYPE_CHECKING, Any, Mapping, Sequence
import urllib.error
from urllib.parse import quote

from . import canonical, wire
from .errors import Denied, Error, Invalid, Missing, Unavailable
from .placement import device_for, registry
from .wire import Wire

if TYPE_CHECKING:
    from .client import Research

__all__ = [
    "DEFAULT_JOBS_NAMESPACE",
    "FLOW_NAMESPACES_PATH",
    "FLOW_EVENTS_PATH",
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

DEFAULT_JOBS_NAMESPACE = "runs"
FLOW_NAMESPACES_PATH = "/v1/flow/namespaces"
FLOW_EVENTS_PATH = "/v1/flow/events"
FLEET_WORKERS_PATH = "/v1/fleet/workers"

DEFAULT_RETRY_POLICY: dict[str, Any] = {
    "initialInterval": "5s",
    "backoffCoefficient": 2.0,
    "maximumInterval": "60s",
    "maximumAttempts": 8,
}

_ONLINE_STATES = {"online", "ready", "idle", "busy", "running", "active"}
_TERMINAL_ACTIVITY_STATES = {
    "ACTIVITY_TASK_STATE_COMPLETED",
    "ACTIVITY_TASK_STATE_FAILED",
    "ACTIVITY_TASK_STATE_CANCELED",
    "ACTIVITY_TASK_STATE_TIMED_OUT",
}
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
_TERMINAL_SSE_EVENTS = {
    "activity.completed",
    "activity.failed",
    "activity.canceled",
    "activity.timedout",
}


@dataclass
class LinkedMachine(Wire):
    """A linked compute or Desktop (`hanzod` / `hanzo link` / `/v1/agent/targets`) machine."""

    id: str = ""
    hostname: str = ""
    status: str = ""
    os: str = ""
    arch: str = ""
    cpus: int = 0
    memory_bytes: int = 0
    memory_gb: float = 0.0
    capacity: str = ""
    gpus: list[dict[str, Any]] = field(default_factory=list)
    capabilities: list[str] = field(default_factory=list)
    backends: list[str] = field(default_factory=list)
    job_queue: str = ""
    task_queue: str = ""
    busy: bool = False
    busy_reason: str = ""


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


def _parse_mem_bytes(val: Any) -> int:
    if isinstance(val, bool) or val is None:
        return 0
    if isinstance(val, (int, float)):
        return max(0, int(val))
    text = str(val).strip()
    m = re.match(r"^([0-9]+(?:\.[0-9]+)?)\s*([a-zA-Z]*)$", text)
    if not m:
        return 0
    num = float(m.group(1))
    unit = m.group(2).lower()
    if unit in ("tib", "tb"):
        return int(num * (1024**4))
    if unit in ("gib", "gb", "g"):
        return int(num * (1024**3))
    if unit in ("mib", "mb", "m"):
        return int(num * (1024**2))
    if unit in ("kib", "kb", "k"):
        return int(num * 1024)
    return int(num)


def _parse_capacity_hint(capacity: str) -> tuple[int, int]:
    cpus = 0
    mem_bytes = 0
    cpu_match = re.search(r"(\d+)\s*(?:vcpu|cpu|cores?)", capacity, flags=re.IGNORECASE)
    if cpu_match:
        cpus = int(cpu_match.group(1))
    mem_match = re.search(r"(\d+(?:\.\d+)?)\s*([tgm]i?b?)\b", capacity, flags=re.IGNORECASE)
    if mem_match:
        mem_bytes = _parse_mem_bytes(f"{mem_match.group(1)} {mem_match.group(2)}")
    return cpus, mem_bytes


def infer_machine_backends(row: Mapping[str, Any]) -> list[str]:
    """Infer supported execution backends (`CUDA`, `ROCM`, `METAL`, `VULKAN`, `CPU`) from worker/target metadata."""
    found: set[str] = {"CPU"}
    spec = row.get("spec") if isinstance(row.get("spec"), Mapping) else {}
    os_name = str(row.get("os") or spec.get("os") or "").strip().lower()
    caps = [str(x).strip().lower() for x in (row.get("capabilities") or []) if x]
    explicit = [str(x).strip().upper() for x in (row.get("backends") or []) if x]
    for b in explicit:
        if b:
            found.add(b)
    hint_blob = " ".join(
        [
            " ".join(caps),
            str(row.get("capacity") or ""),
            str(row.get("label") or ""),
            str(row.get("cpuModel") or ""),
        ]
    ).lower()
    if any(k in hint_blob for k in ("cuda", "nvidia", "gb10", "gh200", "h100", "h200", "a100", "b200", "rtx")):
        found.add("CUDA")
    if "metal" in hint_blob or os_name in ("darwin", "macos", "ios") or any(
        k in hint_blob for k in ("apple m1", "apple m2", "apple m3", "apple m4", "m1 max", "m4 max")
    ):
        found.add("METAL")
    if any(k in hint_blob for k in ("rocm", "hip", "strix", "gfx11", "radeon", "instinct", "ryzen ai max")):
        found.add("ROCM")
    if any(k in hint_blob for k in ("vulkan", "strix", "gfx11", "radeon", "ryzen ai max")):
        found.add("VULKAN")

    gpus = list(row.get("gpus") or spec.get("gpus") or [])
    for gpu in gpus:
        if not isinstance(gpu, Mapping):
            continue
        blob = f"{gpu.get('name', '')} {gpu.get('arch', '')} {gpu.get('vendor', '')}".lower()
        if any(
            k in blob
            for k in ("nvidia", "cuda", "gb10", "gh200", "h100", "h200", "a100", "b200", "rtx", "geforce", "tesla", "sm_")
        ):
            found.add("CUDA")
        if any(k in blob for k in ("apple", "metal", "m1", "m2", "m3", "m4")):
            found.add("METAL")
        if any(k in blob for k in ("amd", "radeon", "instinct", "rocm", "gfx", "mi2", "mi3", "strix")):
            found.add("ROCM")
        if any(k in blob for k in ("vulkan", "radeon", "gfx", "strix")):
            found.add("VULKAN")

    order = ("CUDA", "ROCM", "METAL", "VULKAN", "CPU")
    return [b for b in order if b in found] + sorted(found - set(order))


def resolve_task_queue(client: Research, target: str | None) -> str:
    """Queue names use the registry's device id. Hostnames are selectors only."""
    cleaned = (target or "").strip()
    if not cleaned or cleaned.lower() == "any" or cleaned == DEFAULT_JOBS_NAMESPACE:
        return DEFAULT_JOBS_NAMESPACE
    return "gpu:" + device_for(registry(client), cleaned.removeprefix("gpu:"))


def _extract_busy(source: Mapping[str, Any]) -> tuple[bool | None, str]:
    reason = str(
        source.get("busyReason")
        or source.get("busy_reason")
        or source.get("lastBusyReason")
        or ""
    ).strip()
    if "busy" in source and isinstance(source.get("busy"), bool):
        return bool(source["busy"]), reason
    running = source.get("running")
    if isinstance(running, int) and not isinstance(running, bool) and running > 0:
        return True, reason or f"active_sessions:{running}"
    status = str(source.get("status") or source.get("state") or "").strip().lower()
    if status == "busy":
        return True, reason or "busy"
    if reason:
        return True, reason
    return None, ""


def _canonical_target_handle(item: Mapping[str, Any]) -> str:
    label = str(item.get("label") or "").strip()
    host = str(item.get("host") or item.get("hostname") or "").strip()
    raw_id = str(item.get("id") or "").strip()
    if label and re.match(r"^[a-zA-Z0-9._-]+$", label):
        return label
    if host:
        return host
    return raw_id or label


def list_machines(
    client: Research,
    *,
    only_online: bool = True,
    capability: str | None = None,
    backend: str | None = None,
    exclude_busy: bool = False,
) -> list[LinkedMachine]:
    """Discover linked machines by merging `/v1/fleet/workers` and `/v1/agent/targets` (`evo`, `dgx`, etc.)."""
    fleet_rows: list[Any] = []
    try:
        resp = client.http.get(FLEET_WORKERS_PATH)
        if isinstance(resp, Mapping):
            fleet_rows = list(resp.get("workers") or resp.get("data") or [])
        elif isinstance(resp, list):
            fleet_rows = resp
    except Exception:
        fleet_rows = []

    target_rows: list[Any] = []
    try:
        t_resp = client.http.get("/v1/agent/targets")
        if isinstance(t_resp, Mapping):
            target_rows = list(t_resp.get("targets") or t_resp.get("data") or [])
        elif isinstance(t_resp, list):
            target_rows = t_resp
    except Exception:
        target_rows = []

    by_key: dict[str, LinkedMachine] = {}
    alias_to_key: dict[str, str] = {}

    for item in fleet_rows:
        if not isinstance(item, Mapping):
            continue
        mid = str(item.get("id") or item.get("hostname") or "").strip()
        if not mid:
            continue
        hostname = str(item.get("hostname") or mid).strip()
        status = str(item.get("status") or "unknown").strip()

        busy_flag, busy_reason = _extract_busy(item)
        if busy_flag is None:
            enc_id = quote(mid, safe="")
            try:
                pres = client.http.get(f"{FLOW_NAMESPACES_PATH}/fleet/activities/{enc_id}/{enc_id}")
                if isinstance(pres, Mapping):
                    for sub in (pres, pres.get("input"), pres.get("details"), pres.get("result")):
                        if isinstance(sub, Mapping):
                            b_sub, r_sub = _extract_busy(sub)
                            if b_sub is not None:
                                busy_flag = b_sub
                                busy_reason = r_sub
                                break
            except Exception:
                pass

        gpus = [dict(g) for g in (item.get("gpus") or []) if isinstance(g, Mapping)]
        mem_bytes = _parse_mem_bytes(item.get("memory"))
        if mem_bytes == 0 and gpus:
            mem_bytes = max((_parse_mem_bytes(g.get("memoryTotal")) for g in gpus), default=0)
        mem_gb = round(mem_bytes / float(1024**3), 2) if mem_bytes > 0 else 0.0
        caps = [str(c).strip() for c in (item.get("capabilities") or []) if str(c).strip()]
        backends = infer_machine_backends(item)


        m = LinkedMachine(
            id=mid,
            hostname=hostname,
            status=status,
            os=str(item.get("os") or ""),
            arch=str(item.get("arch") or ""),
            cpus=int(item.get("cpus") or 0),
            memory_bytes=mem_bytes,
            memory_gb=mem_gb,
            capacity=str(item.get("capacity") or ""),
            gpus=gpus,
            capabilities=caps,
            backends=backends,
            busy=bool(busy_flag),
            busy_reason=busy_reason,
        )
        key = mid.lower()
        by_key[key] = m
        alias_to_key[key] = key
        alias_to_key[hostname.lower()] = key
        if key.endswith("-hanzod"):
            alias_to_key[key.removesuffix("-hanzod")] = key

    for item in target_rows:
        if not isinstance(item, Mapping):
            continue
        handle = _canonical_target_handle(item)
        if not handle:
            continue
        host = str(item.get("host") or handle).strip()
        raw_id = str(item.get("id") or "").strip()
        spec = item.get("spec") if isinstance(item.get("spec"), Mapping) else {}
        cap_str = str(item.get("capacity") or "").strip()
        cap_cpus, cap_mem = _parse_capacity_hint(cap_str)

        existing_key = (
            alias_to_key.get(handle.lower())
            or alias_to_key.get(host.lower())
            or (alias_to_key.get(raw_id.lower()) if raw_id else None)
        )
        t_busy, t_reason = _extract_busy(item)
        t_backends = infer_machine_backends(item)
        t_gpus = [dict(g) for g in (spec.get("gpus") or item.get("gpus") or []) if isinstance(g, Mapping)]
        t_mem = _parse_mem_bytes(spec.get("memory")) or cap_mem
        if t_mem == 0 and t_gpus:
            t_mem = max((_parse_mem_bytes(g.get("memoryTotal")) for g in t_gpus), default=0)
        t_cpus = int(spec.get("cpus") or item.get("cpus") or cap_cpus or 0)

        if existing_key and existing_key in by_key:
            m = by_key[existing_key]
            if not m.capacity and cap_str:
                m.capacity = cap_str
            if m.cpus == 0 and t_cpus > 0:
                m.cpus = t_cpus
            if m.memory_bytes == 0 and t_mem > 0:
                m.memory_bytes = t_mem
                m.memory_gb = round(t_mem / float(1024**3), 2)
            if not m.gpus and t_gpus:
                m.gpus = t_gpus
            for b in t_backends:
                if b not in m.backends:
                    m.backends.append(b)
            if not m.busy and t_busy:
                m.busy = True
                m.busy_reason = t_reason
            continue

        status = str(item.get("status") or "offline").strip()
        caps = [
            str(c).strip()
            for c in (item.get("capabilities") or ["research.bench", "research.tick", "hanzod.run"])
            if str(c).strip()
        ]

        m = LinkedMachine(
            id=handle,
            hostname=host,
            status=status,
            os=str(spec.get("os") or item.get("os") or ""),
            arch=str(spec.get("arch") or item.get("arch") or ""),
            cpus=t_cpus,
            memory_bytes=t_mem,
            memory_gb=round(t_mem / float(1024**3), 2) if t_mem > 0 else 0.0,
            capacity=cap_str,
            gpus=t_gpus,
            capabilities=caps,
            backends=t_backends,
            busy=bool(t_busy),
            busy_reason=t_reason,
        )
        key = handle.lower()
        by_key[key] = m
        alias_to_key[key] = key
        alias_to_key[host.lower()] = key
        if raw_id:
            alias_to_key[raw_id.lower()] = key

    want_cap = capability.strip().lower() if (capability and capability.strip()) else None
    want_backend = backend.strip().upper() if (backend and backend.strip()) else None
    filtered: list[LinkedMachine] = []
    devices = registry(client)
    online = {d["id"] for d in devices if d["state"] == "online"}
    for m in by_key.values():
        try:
            device = device_for(devices, m.id)
        except Invalid:
            if m.id == m.hostname or any(d.get("name") == m.id for d in devices):
                continue
            try:
                device = device_for(devices, m.hostname)
            except Invalid:
                continue
        m.job_queue = m.task_queue = "gpu:" + device
        if device not in online:
            m.status = "offline"
        if only_online and m.status.lower() not in _ONLINE_STATES:
            continue
        if exclude_busy and m.busy:
            continue
        if want_cap and want_cap not in {c.lower() for c in m.capabilities}:
            continue
        if want_backend and want_backend not in m.backends:
            continue
        filtered.append(m)
    return filtered


# What a worker reports while the GPU alone is held. A job that names the CPU backend is not held by it.
_GPU_GATES = ("gpu_utilization_high", "local_gpu_lock_held")


def _scheduled(row: Mapping[str, Any]) -> bool:
    return str(row.get("status") or row.get("state") or "").endswith("SCHEDULED")


def why_waiting(row: Mapping[str, Any], machines: Sequence[LinkedMachine]) -> str:
    """Why a scheduled job has not started, from what its machine reports. "" when nothing holds it."""
    spec = row.get("input") if isinstance(row.get("input"), Mapping) else {}
    backend = str(spec.get("required_backend") or "").strip().upper()
    cpu_only = backend == "CPU" or spec.get("cpu_only") is True
    queue = str(row.get("taskQueue") or row.get("task_queue") or "")

    def held(m: LinkedMachine) -> str:
        if m.status.lower() not in _ONLINE_STATES:
            return f"{m.id} is {m.status or 'offline'}; it claims nothing until it is back online"
        if backend and backend not in m.backends:
            return f"{m.id} has no {backend} backend (it has {', '.join(m.backends) or 'none'})"
        if m.busy and m.busy_reason and not (cpu_only and m.busy_reason.startswith(_GPU_GATES)):
            return f"{m.id} is busy: {m.busy_reason}"
        return ""

    released = int(row.get("deferCount") or 0)
    last = str(row.get("lastBusyReason") or "").strip()
    seen = f"released {released} times by its machine, last: {last}" if released and last else ""
    if queue.startswith("gpu:"):
        name = queue.removeprefix("gpu:").lower()
        found = [m for m in machines if m.task_queue == queue or m.id.lower() == name or m.hostname.lower() == name]
        why = held(found[0]) if found else f"no linked machine is named {name}"
        return "; ".join(x for x in (why, seen) if x)
    online = [m for m in machines if m.status.lower() in _ONLINE_STATES and (not backend or backend in m.backends)]
    if not online:
        return f"no machine is online{f' with the {backend} backend' if backend else ''}"
    reasons = [held(m) for m in online]
    why = "; ".join(reasons) if all(reasons) else ""
    return "; ".join(x for x in (why, seen) if x)


def annotate_waiting(client: Research, rows: Any) -> Any:
    """Adds `waiting_on` to each scheduled job in `rows` (one job or a list) that a machine's state explains."""
    jobs = [rows] if isinstance(rows, dict) else rows
    scheduled = [j for j in jobs if isinstance(j, dict) and _scheduled(j)]
    if scheduled:
        machines = list_machines(client, only_online=False)
        for job in scheduled:
            why = why_waiting(job, machines)
            if why:
                job["waiting_on"] = why
    return rows


def _lookup_machine_status_map(client: Research) -> dict[str, str]:
    status_map: dict[str, str] = {}
    try:
        all_machines = list_machines(client, only_online=False)
    except Exception:
        return status_map
    for m in all_machines:
        state = "online" if m.status.lower() in _ONLINE_STATES else "queued_until_online"
        for k in (m.id, m.hostname, m.task_queue.removeprefix("gpu:"), m.id.removesuffix("-hanzod")):
            if k:
                status_map[k.lower()] = state
    return status_map


def _normalize_command_for_dedup(cmd: Any) -> Any:
    """Normalize cosmetic whitespace in shell commands so identical jobs share one dedup key."""
    if isinstance(cmd, str):
        lines = [line.rstrip() for line in cmd.strip().splitlines()]
        if len(lines) <= 1:
            return " ".join(cmd.strip().split())
        return "\n".join(lines).strip()
    if isinstance(cmd, list):
        return [str(part).strip() if isinstance(part, str) else part for part in cmd]
    return cmd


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
        # Terminal prior slot (completed on non-strict rerun, or failed/canceled/timed_out retry):
        # advance deterministically to the next slot so concurrent submitters still converge atomically.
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
    """Dispatch a durable, busy-aware, idempotent standalone activity to `hanzoai/tasks`.

    Duplicate prevention is ON by default:
    - Without `idempotency_key`: prevents concurrent duplicates of the same normalized payload
      on the same queue via deterministic slot IDs (`job-<hash>`) + server-side `aidem/` locking.
      Once a run reaches a terminal state, a subsequent dispatch advances cleanly to `-g2`, etc.
    - With `idempotency_key`: strict across-time idempotency (`idem-<hash>`) — attaches if active,
      reuses the completed result if `COMPLETED`, and advances to `-r2` only if prior attempt failed.
    - Pass `force_new=True` to intentionally opt out and spawn a fresh parallel job.
    """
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
        # Deterministic (ActivityID, RequestID) aligns directly with hanzoai/tasks's
        # atomic `aidem/{ns}/{ActivityID}/{RequestID}` key so simultaneous racers converge.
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


def _refresh_client_token(client: Research) -> bool:
    """Re-fetch a fresh credential via `wire.token()` when a long-lived wait hits 401/403."""
    try:
        import hanzo_login as _login

        _login.forget()
    except Exception:
        pass
    try:
        fresh = wire.token()
    except Exception:
        return False
    if not fresh or fresh == getattr(client.http, "_token", None):
        return False
    client.http._token = fresh
    client.http._checked = False
    return True


def _describe_activity(client: Research, ns: str, job_id: str, run_id: str) -> dict[str, Any]:
    enc_ns = quote(ns, safe="")
    enc_aid = quote(job_id, safe="")
    enc_rid = quote(run_id, safe="")
    path = f"{FLOW_NAMESPACES_PATH}/{enc_ns}/activities/{enc_aid}/{enc_rid}"
    try:
        resp = client.http.get(path)
    except Denied as err:
        if getattr(err, "status", 0) in (401, 403, 0) and _refresh_client_token(client):
            resp = client.http.get(path)
        else:
            raise
    data = dict(resp) if isinstance(resp, Mapping) else {}
    state = str(data.get("status") or data.get("state") or "")
    data.setdefault("id", job_id)
    if state:
        data.setdefault("status", state)
        data.setdefault("state", state)
    return data


def _consume_sse_until_terminal(
    stream: Any,
    ns: str,
    job_id: str,
    run_id: str,
    on_defer: Any,
) -> str | None:
    event_kind = ""
    data_lines: list[str] = []
    while True:
        raw_line = stream.readline()
        if not raw_line:
            return None
        line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
        if line.startswith(":"):
            continue
        if not line:
            if data_lines:
                payload_txt = "\n".join(data_lines)
                data_lines.clear()
                try:
                    ev = json.loads(payload_txt)
                except ValueError:
                    ev = {}
                if isinstance(ev, Mapping):
                    kind = str(ev.get("kind") or event_kind or "")
                    ev_ns = str(ev.get("namespace") or "")
                    ev_wf = str(ev.get("workflow_id") or ev.get("activityId") or ev.get("id") or "")
                    ev_run = str(ev.get("run_id") or ev.get("runId") or "")
                    if (not ev_ns or ev_ns == ns) and ev_wf == job_id and (not ev_run or ev_run == run_id):
                        if kind == "activity.deferred":
                            ev_data = ev.get("data") if isinstance(ev.get("data"), Mapping) else {}
                            on_defer(int(ev_data.get("deferCount") or 1))
                        elif kind in _TERMINAL_SSE_EVENTS:
                            return kind
            event_kind = ""
            continue
        if line.startswith("event:"):
            event_kind = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())


def wait_gpu_job(
    client: Research,
    job_id: str,
    *,
    run_id: str | None = None,
    namespace: str = DEFAULT_JOBS_NAMESPACE,
    timeout_sec: float = 600.0,
    poll_interval_sec: float = 2.0,
    sse_read_timeout_sec: float = 15.0,
) -> dict[str, Any]:
    """Wait for activity completion via immediate status pre-check + bounded-timeout SSE stream.

    - Checks `GET /v1/flow/namespaces/<ns>/activities/<id>/<run_id>` immediately BEFORE opening SSE
      so sub-50ms jobs on `evo`/`dgx` return immediately without opening SSE.
    - Bounds each SSE socket read window (`sse_read_timeout_sec`, default 15s) so missed SSE events
      re-check activity status periodically without hanging until `timeout_sec`.
    - Refreshes bearer credentials via `wire.token()` on `401`/`403` during long waits.
    """
    import socket as _socket

    ns = (namespace or "").strip() or DEFAULT_JOBS_NAMESPACE
    aid = job_id.strip()
    rid = (run_id or job_id).strip()

    start = time.monotonic()
    base_budget = max(0.05, float(timeout_sec))
    sse_window = max(0.05, float(sse_read_timeout_sec))
    deadline = start + base_budget
    hard_deadline = start + max(base_budget * 3.0, base_budget + 120.0)
    seen_defers = 0
    sse_supported = True
    reconnect_attempt = 0

    def _note_defer(defer_count: int) -> None:
        nonlocal deadline, seen_defers
        if defer_count > seen_defers:
            extra = min(30.0, max(0.05, base_budget * 0.25)) * (defer_count - seen_defers)
            deadline = min(hard_deadline, deadline + extra)
            seen_defers = defer_count

    while True:
        # Always check activity status immediately BEFORE opening SSE (or sleeping).
        snap0 = _describe_activity(client, ns, aid, rid)
        st0 = str(snap0.get("status") or snap0.get("state") or "")
        if st0 in _TERMINAL_ACTIVITY_STATES:
            return snap0
        _note_defer(int(snap0.get("deferCount") or 0))

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            dc = int(snap0.get("deferCount") or seen_defers)
            busy_note = snap0.get("lastBusyReason") or ""
            suffix = f", deferCount={dc}, lastBusyReason={busy_note!r}" if dc or busy_note else ""
            why = annotate_waiting(client, dict(snap0)).get("waiting_on")
            suffix += f", waiting_on={why!r}" if why else ""
            raise Error(f"timed out waiting for gpu job {aid!r} (last state: {st0!r}{suffix})")

        if sse_supported:
            stream = None
            periodic_recheck = False
            auth_refreshed = False
            try:
                per_read_timeout = min(sse_window, max(0.05, remaining))
                stream = client.http.open_stream(FLOW_EVENTS_PATH, timeout=per_read_timeout)
                term_event = _consume_sse_until_terminal(stream, ns, aid, rid, _note_defer)
                snap = _describe_activity(client, ns, aid, rid)
                st = str(snap.get("status") or snap.get("state") or "")
                if st in _TERMINAL_ACTIVITY_STATES or term_event is not None:
                    return snap
                reconnect_attempt += 1
            except urllib.error.HTTPError as http_err:
                if http_err.code in (401, 403):
                    if _refresh_client_token(client):
                        auth_refreshed = True
                        reconnect_attempt = 0
                    else:
                        raise Denied("flow SSE stream refused (401/403)", http_err.code, "GET", FLOW_EVENTS_PATH) from None
                elif http_err.code in (404, 405, 501):
                    sse_supported = False
                else:
                    reconnect_attempt += 1
            except Denied as denied_err:
                if getattr(denied_err, "status", 0) in (401, 403, 0) and _refresh_client_token(client):
                    auth_refreshed = True
                    reconnect_attempt = 0
                else:
                    raise
            except (TimeoutError, _socket.timeout):
                # Bounded per-SSE-read socket timeout elapsed: loop around immediately to re-check status!
                periodic_recheck = True
                reconnect_attempt = 0
            except (urllib.error.URLError, ConnectionError, OSError) as net_err:
                reason = getattr(net_err, "reason", net_err)
                if isinstance(reason, (TimeoutError, _socket.timeout)):
                    periodic_recheck = True
                    reconnect_attempt = 0
                else:
                    reconnect_attempt += 1
            finally:
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass

            if sse_supported:
                if periodic_recheck or auth_refreshed:
                    continue
                rem = deadline - time.monotonic()
                if rem <= 0:
                    continue
                backoff = min(rem, min(15.0, 0.25 * (2 ** min(reconnect_attempt, 5))))
                time.sleep(backoff)
                continue

        # Fallback only if server endpoint does not expose `/v1/flow/events` SSE.
        rem = deadline - time.monotonic()
        if rem > 0:
            time.sleep(min(rem, max(0.01, float(poll_interval_sec))))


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
            # The key is independent of the selected machine. Concurrent dispatches
            # converge on the same activity even if their capacity snapshots differ.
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
        for idx, item in enumerate(items):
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
            for idx, item in enumerate(items):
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
                            machine_status_hint="online" if t_id != "any" else "online",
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
        if _normalize_command_for_dedup(ex_inp.get("command")) != _normalize_command_for_dedup(act_input.get("command")):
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
