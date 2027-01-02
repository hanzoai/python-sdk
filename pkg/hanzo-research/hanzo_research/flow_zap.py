"""Canonical native binary ZAP v2 live event streaming for GPU & flow jobs (`/v1/zap` + `/v1/ws`).

Reuses :mod:`hanzoai.zap_v2` (single shared wire codec + RFC 6455 binary WebSocket client)
without duplicating envelope framing:
  - Immediate status pre-check (`GET /v1/flow/namespaces/<ns>/activities/<id>/<run_id>`)
  - Binary `POST /v1/zap` durable `seq` cursor replay (`0x0010` Subscribe -> `0x0013` EventPush)
  - Binary `/v1/ws` live subscribe (`0x0001` Auth -> `0x0010` Subscribe on `t-<org>-workflow.events`
    and `t-<org>-workflow.gpu` -> `0x0013` EventPush -> `0x0012` Ack)
  - Automatic bearer token refresh on `401`/`403` and bounded per-read timeout re-checks
  - Backward-compatible fallback to legacy `/v1/flow/events` SSE / polling only when a server
    returns `404`/`405`/`501` on both `/v1/zap` and `/v1/ws`
"""

from __future__ import annotations

import sys
import json
import time
import socket
import urllib.error
import importlib.util
from typing import TYPE_CHECKING, Any, Mapping, Callable
from pathlib import Path
from urllib.parse import quote

from . import wire
from .errors import Error, Denied
from .machines import FLOW_NAMESPACES_PATH, DEFAULT_JOBS_NAMESPACE, annotate_waiting

if TYPE_CHECKING:
    from .client import Research

__all__ = [
    "FLOW_ZAP_PATH",
    "FLOW_WS_PATH",
    "FLOW_EVENTS_PATH",
    "FLOW_EVENTS_TOPIC",
    "FLOW_GPU_TOPIC",
    "wait_gpu_job",
]

FLOW_ZAP_PATH = "/v1/zap"
FLOW_WS_PATH = "/v1/ws"
FLOW_EVENTS_PATH = "/v1/flow/events"
FLOW_EVENTS_TOPIC = "workflow.events"
FLOW_GPU_TOPIC = "workflow.gpu"

_TERMINAL_ACTIVITY_STATES = {
    "ACTIVITY_TASK_STATE_COMPLETED",
    "ACTIVITY_TASK_STATE_FAILED",
    "ACTIVITY_TASK_STATE_CANCELED",
    "ACTIVITY_TASK_STATE_TIMED_OUT",
}
_TERMINAL_FLOW_EVENTS = {
    "activity.completed",
    "activity.failed",
    "activity.canceled",
    "activity.timedout",
    "run.completed",
    "run.failed",
    "run.canceled",
    "run.timedout",
}
_TERMINAL_STATUS_LOWER = {
    "completed",
    "failed",
    "canceled",
    "cancelled",
    "timed_out",
    "timedout",
}

_ZAP_V2_CACHE: Any = None


def _zap_v2() -> Any:
    """Resolve the shared :mod:`hanzoai.zap_v2` binary wire module once."""
    global _ZAP_V2_CACHE
    if _ZAP_V2_CACHE is not None:
        return _ZAP_V2_CACHE
    try:
        from hanzoai import zap_v2 as mod  # type: ignore[import-not-found]

        _ZAP_V2_CACHE = mod
        return mod
    except ImportError:
        pass
    try:
        from . import _zap_v2 as mod  # type: ignore[attr-defined]

        _ZAP_V2_CACHE = mod
        return mod
    except ImportError:
        pass
    sibling = Path(__file__).resolve().parents[2] / "hanzoai" / "zap_v2.py"
    if sibling.is_file():
        spec = importlib.util.spec_from_file_location("hanzoai.zap_v2", sibling)
        if spec is not None and spec.loader is not None:
            mod = importlib.util.module_from_spec(spec)
            sys.modules.setdefault("hanzoai.zap_v2", mod)
            spec.loader.exec_module(mod)
            _ZAP_V2_CACHE = mod
            return mod
    raise ImportError("hanzoai.zap_v2 wire module is unavailable")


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


def _client_bearer_bytes(client: Research, refresh: bool = False) -> bytes:
    if refresh:
        _refresh_client_token(client)
    tok = getattr(client.http, "token", "") or ""
    clean = _zap_v2().strip_bearer_prefix(str(tok))
    return clean.encode("utf-8") if clean else b""


def _classify_json_event(
    ev: Mapping[str, Any],
    ns: str,
    job_id: str,
    run_id: str,
    default_kind: str = "",
) -> tuple[str, Any] | None:
    kind = str(ev.get("kind") or ev.get("event") or default_kind or "")
    status = str(ev.get("status") or "")
    ev_ns = str(ev.get("namespace") or "")
    ev_wf = str(ev.get("workflow_id") or ev.get("activityId") or ev.get("flow_id") or ev.get("id") or "")
    ev_run = str(ev.get("run_id") or ev.get("runId") or "")
    if ev_ns and ev_ns != ns:
        return None
    if ev_wf:
        if ev_wf != job_id:
            return None
        if ev_run and ev_run != run_id:
            return None
    elif ev_run:
        if ev_run != run_id and ev_run != job_id:
            return None
    else:
        return None

    if kind == "activity.deferred":
        ev_data = ev.get("data") if isinstance(ev.get("data"), Mapping) else {}
        return ("deferred", int(ev_data.get("deferCount") or 1))
    if (
        kind in _TERMINAL_FLOW_EVENTS
        or status in _TERMINAL_ACTIVITY_STATES
        or status.lower() in _TERMINAL_STATUS_LOWER
    ):
        return ("terminal", kind or status)
    return None


def _classify_zap_push(
    push: Any,
    ns: str,
    job_id: str,
    run_id: str,
) -> tuple[str, Any] | None:
    payload: bytes = push.payload
    if not payload:
        return None
    stripped = payload.lstrip()
    if stripped.startswith(b"{"):
        try:
            ev = json.loads(stripped.decode("utf-8", "replace"))
        except ValueError:
            return None
        if isinstance(ev, Mapping):
            return _classify_json_event(ev, ns, job_id, run_id)
        return None

    zap = _zap_v2()
    if push.topic.endswith(FLOW_GPU_TOPIC) or payload[0] == zap.ZAP_WIRE_VERSION:
        try:
            wake = zap.decode_workflow_wake_push(payload)
        except ValueError:
            return None
        if (not wake.namespace or wake.namespace == ns) and (
            not wake.workflow_id or wake.workflow_id == job_id
        ):
            return ("wake", wake.reason)
    return None


def _replay_flow_events_zap(
    client: Research,
    org: str | None,
    cursor: int,
    ns: str,
    job_id: str,
    run_id: str,
    on_defer: Callable[[int], None],
    *,
    timeout: float,
) -> tuple[int, str | None, bool]:
    """Replay missed workflow events via binary `POST /v1/zap` (`0x0010` Subscribe).

    Returns `(updated_cursor, signal_or_none, replay_supported)`.
    Raises `Denied` on unrecoverable 401/403.
    """
    post_zap = getattr(client.http, "post_zap", None)
    if not callable(post_zap):
        return cursor, None, False

    zap = _zap_v2()
    topic = zap.tenant_subject(org, FLOW_EVENTS_TOPIC)
    sub_id, promise_id = 1, 1

    def _send(refresh: bool) -> tuple[int, bytes]:
        cap = _client_bearer_bytes(client, refresh=refresh)
        req_env = zap.build_zap_request(
            zap.ZAP_METHOD_SUBSCRIBE,
            promise_id,
            cap=cap,
            payload=zap.encode_zap_subscribe(sub_id, cursor, topic),
        )
        return post_zap(FLOW_ZAP_PATH, req_env, timeout=timeout, content_type=zap.ZAP_CONTENT_TYPE)

    status, raw = _send(False)
    if status in (401, 403):
        if _refresh_client_token(client):
            status, raw = _send(False)
        if status in (401, 403):
            _, detail = zap.decode_zap_error_detail(raw, status)
            raise Denied(detail or "flow ZAP replay refused (401/403)", status, "POST", FLOW_ZAP_PATH) from None
    if status in (404, 405, 501):
        return cursor, None, False
    if not 200 <= status <= 299:
        raise OSError(f"flow ZAP replay failed (HTTP {status})")

    frames = zap.parse_zap_frames(raw)
    if len(frames) == 1 and frames[0].status in (401, 403):
        if _refresh_client_token(client):
            status, raw = _send(False)
            if not 200 <= status <= 299:
                raise OSError(f"flow ZAP replay failed after refresh (HTTP {status})")
            frames = zap.parse_zap_frames(raw)
        if len(frames) == 1 and frames[0].status in (401, 403):
            _, detail = zap.decode_zap_error_detail(frames[0].body, frames[0].status)
            raise Denied(
                detail or "flow ZAP replay refused (401/403)",
                frames[0].status,
                "POST",
                FLOW_ZAP_PATH,
            ) from None

    latest = cursor
    signal: str | None = None
    for frame in frames:
        if not 200 <= frame.status <= 299:
            _, detail = zap.decode_zap_error_detail(frame.body, frame.status)
            if frame.status in (401, 403):
                raise Denied(detail or "flow ZAP replay refused", frame.status, "POST", FLOW_ZAP_PATH) from None
            raise OSError(detail or f"flow ZAP replay error ({frame.status})")
        if zap.is_zap_event_push(frame.body):
            push = zap.decode_zap_event_push(frame.body)
            if push.seq > latest:
                latest = push.seq
            classified = _classify_zap_push(push, ns, job_id, run_id)
            if classified is not None:
                kind, val = classified
                if kind == "deferred":
                    on_defer(int(val))
                elif kind in ("terminal", "wake"):
                    signal = str(val)
        elif frame.promise_id == promise_id and len(frame.body) >= 13:
            ack = zap.decode_zap_subscribe_ack(frame.body)
            if ack.latest_seq > latest:
                latest = ack.latest_seq
    return latest, signal, True


def _consume_sse_until_terminal(
    stream: Any,
    ns: str,
    job_id: str,
    run_id: str,
    on_defer: Callable[[int], None],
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
                    classified = _classify_json_event(ev, ns, job_id, run_id, default_kind=event_kind)
                    if classified is not None:
                        kind, val = classified
                        if kind == "deferred":
                            on_defer(int(val))
                        elif kind == "terminal":
                            return str(val)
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
    """Wait for activity completion via immediate status pre-check + canonical binary ZAP v2.

    - Checks `GET /v1/flow/namespaces/<ns>/activities/<id>/<run_id>` immediately BEFORE opening
      any stream so sub-50ms jobs on linked GPU workers return immediately.
    - Replays missed events over binary `POST /v1/zap` (`0x0010` Subscribe) from a durable `seq`
      cursor and streams live updates over binary WebSocket `/v1/ws` (`0x0001` Auth -> `0x0010`
      Subscribe on `t-<org>-workflow.events` and `t-<org>-workflow.gpu` -> `0x0013` EventPush ->
      `0x0012` Ack).
    - Bounds each socket read window (`sse_read_timeout_sec`, default 15s) so missed events trigger
      an immediate status re-check and cursor-preserving reconnect.
    - Refreshes bearer credentials via `wire.token()` on `401`/`403` during long waits.
    - Falls back to legacy `/v1/flow/events` SSE / polling only if the server returns `404`/`405`/`501`
      on both `/v1/zap` and `/v1/ws`.
    """
    ns = (namespace or "").strip() or DEFAULT_JOBS_NAMESPACE
    aid = job_id.strip()
    rid = (run_id or job_id).strip()

    start = time.monotonic()
    base_budget = max(0.05, float(timeout_sec))
    read_window = max(0.05, float(sse_read_timeout_sec))
    deadline = start + base_budget
    hard_deadline = start + max(base_budget * 3.0, base_budget + 120.0)
    seen_defers = 0

    zap = _zap_v2()
    resolved_org: str | None = getattr(client.http, "org", None)
    cursor = 0
    zap_replay_supported = callable(getattr(client.http, "post_zap", None))
    zap_ws_supported = bool(getattr(client.http, "base", ""))
    sse_supported = callable(getattr(client.http, "open_stream", None))
    reconnect_attempt = 0

    def _note_defer(defer_count: int) -> None:
        nonlocal deadline, seen_defers
        if defer_count > seen_defers:
            extra = min(30.0, max(0.05, base_budget * 0.25)) * (defer_count - seen_defers)
            deadline = min(hard_deadline, deadline + extra)
            seen_defers = defer_count

    def _make_zap_fault(status: int, body: bytes) -> Exception:
        _, detail = zap.decode_zap_error_detail(body, status)
        if status in (401, 403):
            return Denied(detail or "flow ZAP stream refused (401/403)", status, "GET", FLOW_WS_PATH)
        return Error(detail or f"flow ZAP stream error ({status})", status, "GET", FLOW_WS_PATH)

    while True:
        # Always check activity status immediately BEFORE opening ZAP/SSE (or sleeping).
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

        per_read_timeout = min(read_window, max(0.05, remaining))

        # 1. Primary path: canonical native binary ZAP v2 (POST /v1/zap replay + /v1/ws live stream).
        if zap_replay_supported or zap_ws_supported:
            periodic_recheck = False
            auth_refreshed = False

            if zap_replay_supported:
                try:
                    cursor, replay_sig, ok_replay = _replay_flow_events_zap(
                        client,
                        resolved_org,
                        cursor,
                        ns,
                        aid,
                        rid,
                        _note_defer,
                        timeout=per_read_timeout,
                    )
                    if not ok_replay:
                        zap_replay_supported = False
                    elif replay_sig is not None:
                        snap = _describe_activity(client, ns, aid, rid)
                        st = str(snap.get("status") or snap.get("state") or "")
                        if st in _TERMINAL_ACTIVITY_STATES:
                            return snap
                except Denied:
                    raise
                except (TimeoutError, socket.timeout):
                    periodic_recheck = True
                    reconnect_attempt = 0
                except (urllib.error.URLError, ConnectionError, OSError, ValueError):
                    pass

            if zap_ws_supported and not periodic_recheck:
                ws_url = f"{zap.to_ws_base(client.http.base)}{FLOW_WS_PATH}"
                subjects = (
                    zap.tenant_subject(resolved_org, FLOW_EVENTS_TOPIC),
                    zap.tenant_subject(resolved_org, FLOW_GPU_TOPIC),
                )

                def _on_auth_ack(ack: Any) -> None:
                    nonlocal resolved_org
                    if ack.org and not resolved_org:
                        resolved_org = ack.org

                def _on_sub_ack(ack: Any) -> None:
                    nonlocal cursor
                    if ack.latest_seq > cursor:
                        cursor = ack.latest_seq

                try:
                    got_terminal = False
                    for push in zap.iter_zap_ws_pushes(
                        ws_url,
                        subjects,
                        cursor,
                        lambda refresh: _client_bearer_bytes(client, refresh=refresh),
                        _make_zap_fault,
                        can_refresh=True,
                        timeout=per_read_timeout,
                        auth_first=True,
                        on_auth_ack=_on_auth_ack,
                        on_subscribe_ack=_on_sub_ack,
                    ):
                        if push.seq > cursor:
                            cursor = push.seq
                        classified = _classify_zap_push(push, ns, aid, rid)
                        if classified is None:
                            continue
                        kind, val = classified
                        if kind == "deferred":
                            _note_defer(int(val))
                        elif kind == "terminal":
                            got_terminal = True
                            break
                        elif kind == "wake":
                            snap = _describe_activity(client, ns, aid, rid)
                            st = str(snap.get("status") or snap.get("state") or "")
                            if st in _TERMINAL_ACTIVITY_STATES:
                                return snap

                    snap = _describe_activity(client, ns, aid, rid)
                    st = str(snap.get("status") or snap.get("state") or "")
                    if st in _TERMINAL_ACTIVITY_STATES or got_terminal:
                        return snap
                    reconnect_attempt += 1
                except zap.ZapWebSocketUpgradeError as upg_err:
                    if upg_err.status_code in (401, 403):
                        if _refresh_client_token(client):
                            auth_refreshed = True
                            reconnect_attempt = 0
                        else:
                            raise Denied(
                                f"flow ZAP WebSocket refused ({upg_err.status_code})",
                                upg_err.status_code,
                                "GET",
                                FLOW_WS_PATH,
                            ) from None
                    elif upg_err.status_code in (404, 405, 501):
                        zap_ws_supported = False
                    else:
                        reconnect_attempt += 1
                except Denied as denied_err:
                    if getattr(denied_err, "status", 0) in (401, 403, 0) and _refresh_client_token(client):
                        auth_refreshed = True
                        reconnect_attempt = 0
                    else:
                        raise
                except (TimeoutError, socket.timeout):
                    periodic_recheck = True
                    reconnect_attempt = 0
                except (ConnectionError, OSError, ValueError, Error):
                    reconnect_attempt += 1

            if zap_replay_supported or zap_ws_supported:
                if periodic_recheck or auth_refreshed:
                    continue
                rem = deadline - time.monotonic()
                if rem <= 0:
                    continue
                backoff = min(rem, min(15.0, 0.25 * (2 ** min(reconnect_attempt, 5))))
                time.sleep(backoff)
                continue

        # 2. Legacy compatibility fallback ONLY if server does not expose `/v1/zap` or `/v1/ws`.
        if sse_supported:
            stream = None
            periodic_recheck = False
            auth_refreshed = False
            try:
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
            except (TimeoutError, socket.timeout):
                periodic_recheck = True
                reconnect_attempt = 0
            except (urllib.error.URLError, ConnectionError, OSError) as net_err:
                reason = getattr(net_err, "reason", net_err)
                if isinstance(reason, (TimeoutError, socket.timeout)):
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

        # 3. Bounded polling fallback only when neither ZAP v2 nor legacy SSE is exposed.
        rem = deadline - time.monotonic()
        if rem > 0:
            time.sleep(min(rem, max(0.01, float(poll_interval_sec))))
