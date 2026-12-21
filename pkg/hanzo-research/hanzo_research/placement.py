"""Place Science jobs on opted-in workers with a fresh matching engine and capacity."""

from __future__ import annotations

import math
import re
import time
from collections import Counter
from datetime import datetime
from typing import Any, Mapping, Sequence
from urllib.parse import quote

from .errors import Error, Invalid, Unavailable

DEVICE = re.compile(r"(?:dev|src)_[0-9a-f]{32}")
PINS = ("base_model_sha256", "weights_sha256", "config_sha256", "adapter_sha256")


def _arch(value: str) -> str:
    name = value.strip().lower()
    return {"x86_64": "amd64", "x64": "amd64", "aarch64": "arm64"}.get(name, name)


def requirements(item: dict[str, Any], backend: str | None, memory: float | None) -> dict[str, Any]:
    """Validate requests before discovery. Keep worker admission and selection identical."""
    data = dict(item)
    if any(k in data for k in ("target_machine", "placement_device", "taskQueue", "task_queue")):
        raise Invalid("a pool selects one device, so omit any target or queue")
    if data.get("allow_when_busy") or data.get("when_idle_only", True) is not True:
        raise Invalid("pool jobs require an idle worker")
    requested = data.get("required_backend", backend)
    if not isinstance(requested, str) or not requested.strip():
        raise Invalid("a pool job requires an execution backend")
    if backend and requested.strip().upper() != backend.strip().upper():
        raise Invalid("conflicting backends")
    data["required_backend"] = requested.strip().upper()
    if "required_arch" in data:
        arch = data["required_arch"]
        if not isinstance(arch, str) or not _arch(arch):
            raise Invalid("required_arch must name a host architecture")
        data["required_arch"] = _arch(arch)
    if "required_identity" in data:
        pins = data["required_identity"]
        if not isinstance(pins, dict) or not pins or not set(pins) <= set(PINS):
            raise Invalid("required_identity must contain exact engine digests")
        for key, value in pins.items():
            if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value) or not int(value, 16):
                raise Invalid(f"invalid {key}")
        if not {"base_model_sha256", "weights_sha256"}.intersection(pins):
            raise Invalid("an identity requires a base or weights pin")
    sizes = [value for value in (memory, data.get("min_memory_gb"), data.get("memory_gb")) if value is not None]
    if not sizes or any(type(v) not in (float, int) or not math.isfinite(v) or v <= 0 for v in sizes):
        raise Invalid("pool jobs require a positive finite memory budget in GiB")
    data["memory_gb"] = math.ceil(max(sizes))
    if data["required_backend"] == "CPU":
        if data.get("gpu_count", 0) != 0:
            raise Invalid("a CPU job cannot reserve a GPU")
        data["gpu_count"] = 0
    return data


def _time(value: Any) -> float:
    try:
        instant = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return instant.timestamp() if instant.tzinfo is not None else 0
    except (ValueError, OverflowError, OSError):
        return 0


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
    # A machine can hold several registrations: its desktop, its fleet daemon, and the
    # stale rows of earlier daemons. Only a live one polls, so the live one wins; when
    # both the desktop and the daemon are live, only the daemon polls its node queue.
    # An explicit device id stays exact.
    live = [d for d in matches if d["state"] == "online"] or matches
    nodes = [d for d in live if d.get("fleet") is True and d.get("kind") == "node"]
    choices = nodes or live
    if len(choices) != 1:
        raise Invalid(f"{name}: expected one linked device accepting jobs, found {len(choices)}")
    return choices[0]["id"]


def report(client: Any, worker: str) -> Mapping[str, Any]:
    key = quote(worker, safe="")
    # The activity's input is fixed at registration. Only the most recent
    # heartbeat records the queues the daemon polls and what is loaded now.
    path = f"/v1/workflow/namespaces/fleet/activities/{key}/{key}"
    try:
        # History ids restart at registration. Pages past the active length can
        # contain another session's events, even when read in reverse.
        current = client.http.get(path)
        if not isinstance(current, dict) or current.get("status") != "ACTIVITY_TASK_STATE_STARTED":
            return {}
        end = current.get("historyLength")
        at = _time(current.get("lastHeartbeatTime"))
        if type(end) is not int or end < 1 or not -5 <= time.time() - at <= 90:
            return {}
        event = client.http.get(f"{path}/history?after={end - 1}&pageSize=1")["events"][0]
        if (event["eventType"] != "ACTIVITY_TASK_HEARTBEAT" or event["eventId"] != end
                or _time(event["eventTime"]) != at or time.time() - at > 90):
            return {}
        details = event["attributes"]["details"]
        if isinstance(details, dict):
            return details
    except (Error, IndexError, KeyError, TypeError):
        pass
    return {}


def _eligible(report: Mapping[str, Any], request: Mapping[str, Any]) -> bool:
    if report.get("busy") is not False or report.get("active_research_runs") != 0 or report.get("active_dev_sessions") != 0:
        return False
    card = report.get("placement")
    if not isinstance(card, dict) or not isinstance(card.get("backends"), list):
        return False
    backend = request["required_backend"]
    if backend not in card["backends"]:
        return False
    if backend != "CPU" and (type(card.get("gpu_count")) is not int or card["gpu_count"] < 1):
        return False
    if type(card.get("available_gib")) is not int or card["available_gib"] < request["memory_gb"]:
        return False
    if "required_arch" in request and card.get("arch") != request["required_arch"]:
        return False
    pins = request.get("required_identity")
    if pins:
        active = card.get("identity")
        if not isinstance(active, dict) or active.get("adapter_sha256") != pins.get("adapter_sha256"):
            return False
        if any(active.get(k) != v for k, v in pins.items()):
            return False
    return True


def choose(client: Any, machines: Sequence[Any], pool: Sequence[str], request: Mapping[str, Any],
           load: Counter[str], key: str) -> str:
    """Pick a least-loaded device. Ties use stable rendezvous hashing across clients."""
    import hashlib

    candidates = []
    seen = set()
    for worker in machines:
        if worker.busy or worker.status.lower() != "online":
            continue
        if worker.hostname not in pool and worker.id not in pool and not any(DEVICE.fullmatch(k) for k in pool):
            continue
        observed = report(client, worker.id)
        if not _eligible(observed, request):
            continue
        card = observed["placement"]
        device = card.get("device_id")
        if not isinstance(device, str) or not DEVICE.fullmatch(device) or card.get("queue") != f"gpu:{device}":
            continue
        if worker.task_queue != card["queue"] or not {device, worker.hostname, worker.id}.intersection(pool):
            continue
        if device in seen:
            raise Unavailable("multiple workers reported the same device")
        seen.add(device)
        balance = hashlib.sha256(f"{key}:{device}".encode()).digest()
        candidates.append((load[device], balance, device))
    if not candidates:
        raise Unavailable("no idle pool member reports the required device, memory and engine identity")
    return min(candidates)[2]
