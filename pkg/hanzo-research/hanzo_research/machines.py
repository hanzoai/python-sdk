"""Linked-machine (`hanzod` / `hanzo link`) discovery and waiting-reason diagnostics."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Mapping, Sequence
from dataclasses import field, dataclass
from urllib.parse import quote

from .wire import Wire
from .errors import Invalid
from .placement import registry, device_for

if TYPE_CHECKING:
    from .client import Research

__all__ = [
    "DEFAULT_JOBS_NAMESPACE",
    "FLOW_NAMESPACES_PATH",
    "FLEET_WORKERS_PATH",
    "LinkedMachine",
    "infer_machine_backends",
    "parse_targets",
    "resolve_task_queue",
    "list_machines",
    "why_waiting",
    "annotate_waiting",
]

DEFAULT_JOBS_NAMESPACE = "runs"
FLOW_NAMESPACES_PATH = "/v1/flow/namespaces"
FLEET_WORKERS_PATH = "/v1/fleet/workers"

_ONLINE_STATES = {"online", "ready", "idle", "busy", "running", "active"}
# What a worker reports while the GPU alone is held. A job that names the CPU backend is not held by it.
_GPU_GATES = ("gpu_utilization_high", "local_gpu_lock_held")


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
