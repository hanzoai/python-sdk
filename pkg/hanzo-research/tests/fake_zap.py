"""Local binary ZAP v2 mock handlers (`/v1/zap` + `/v1/ws`) for `hanzo-research` tests."""

from __future__ import annotations

import json
import time
import base64
import struct
import hashlib
from typing import Any

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _build_zap_response(status: int, promise_id: int, body: bytes = b"") -> bytes:
    total = 36 + len(body)
    body_rel = 8 if body else 0
    hdr = struct.pack(
        "<4sHHIIIIIII",
        b"ZAP\x00",
        2,
        200 << 8,
        16,
        total,
        status,
        promise_id,
        0,
        body_rel,
        len(body),
    )
    return hdr + body


def _parse_zap_request(raw: bytes) -> tuple[int, int, bytes, bytes]:
    assert raw[:4] == b"ZAP\x00"
    ver, flags, root, _total = struct.unpack_from("<HHII", raw, 4)
    assert ver == 2 and flags == (200 << 8)
    method, promise_id, _target, cap_rel, cap_len, pay_rel, pay_len = struct.unpack_from("<IIIIIII", raw, root)
    cap = raw[root + 12 + cap_rel : root + 12 + cap_rel + cap_len] if cap_len else b""
    payload = raw[root + 20 + pay_rel : root + 20 + pay_rel + pay_len] if pay_len else b""
    return method, promise_id, cap, payload


def _encode_auth_ack(sess_id: int, org: str, subject: str) -> bytes:
    ob = org.encode("utf-8")
    sb = subject.encode("utf-8")
    return struct.pack("<BQH", 1, sess_id, len(ob)) + ob + struct.pack("<H", len(sb)) + sb


def _encode_sub_ack(sub_id: int, latest_seq: int) -> bytes:
    return struct.pack("<BIQ", 1, sub_id, latest_seq)


def _encode_event_push(seq: int, sub_id: int, topic: str, payload: bytes) -> bytes:
    tb = topic.encode("utf-8")
    return struct.pack("<IBQIH", 0x0013, 1, seq, sub_id, len(tb)) + tb + struct.pack("<I", len(payload)) + payload


def encode_wf_wake_payload(reason: int, ns: str, queue: str, wf_id: str) -> bytes:
    """Encode binary `workflow.gpu` wake payload (`EncodeWfWakePushBin[4:]`)."""
    out = bytearray([1, reason & 0xFF])
    for s in (ns, queue, wf_id):
        b = s.encode("utf-8")
        out.extend(struct.pack("<H", len(b)))
        out.extend(b)
    return bytes(out)


def _ws_server_frame(opcode: int, payload: bytes) -> bytes:
    n = len(payload)
    first = 0x80 | (opcode & 0x0F)
    if n < 126:
        return struct.pack("!BB", first, n) + payload
    if n < 65536:
        return struct.pack("!BBH", first, 126, n) + payload
    return struct.pack("!BBQ", first, 127, n) + payload


def _ws_read_exact(conn: Any, n: int) -> bytes | None:
    buf = bytearray()
    while len(buf) < n:
        try:
            chunk = conn.recv(n - len(buf))
        except OSError:
            return None
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


def _ws_read_frame(conn: Any) -> tuple[int, bytes] | None:
    hdr = _ws_read_exact(conn, 2)
    if hdr is None:
        return None
    opcode = hdr[0] & 0x0F
    masked = (hdr[1] & 0x80) != 0
    length = hdr[1] & 0x7F
    if length == 126:
        ext = _ws_read_exact(conn, 2)
        if ext is None:
            return None
        length = struct.unpack("!H", ext)[0]
    elif length == 127:
        ext = _ws_read_exact(conn, 8)
        if ext is None:
            return None
        length = struct.unpack("!Q", ext)[0]
    mask = _ws_read_exact(conn, 4) if masked else None
    payload = _ws_read_exact(conn, length) if length else b""
    if payload is None:
        return None
    if mask is not None:
        payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
    return opcode, payload


def _auth_token(fake: Any, raw_tok: str) -> tuple[int, dict[str, Any] | None]:
    tok = raw_tok.strip()
    if tok.lower().startswith("bearer "):
        tok = tok[7:].strip()
    if not tok:
        return 401, None
    if tok in fake.expired:
        return 401, None
    who = fake.principal({"Authorization": f"Bearer {tok}"})
    if who is None:
        return 403, None
    return 200, who


def handle_zap_http(fake: Any, raw_body: bytes, headers: Any) -> tuple[int, bytes]:
    """Handle `POST /v1/zap` binary Subscribe replay (`0x0010`)."""
    method, promise_id, cap, payload = _parse_zap_request(raw_body)
    assert method == 0x0010
    tok = cap.decode("utf-8", "replace") or (headers.get("Authorization") or "")
    status, who = _auth_token(fake, tok)
    if status != 200 or who is None:
        return 200, _build_zap_response(status, promise_id, b"IAM bearer required")

    ver, sub_id, cursor, tlen = struct.unpack_from("<BIQH", payload, 0)
    assert ver == 1
    topic = payload[15 : 15 + tlen].decode("utf-8")
    with fake.lock:
        fake.zap_replays.append({"sub_id": sub_id, "cursor": cursor, "topic": topic, "org": who["org"]})
        matched = [
            (seq, ev_topic, ev_payload)
            for (seq, ev_topic, ev_payload) in fake.zap_replay_events
            if seq > cursor and (ev_topic == topic or ev_topic.endswith(topic))
        ]
        latest = max([fake.zap_seq, cursor, *(e[0] for e in matched)])

    frames = [_build_zap_response(200, promise_id, _encode_sub_ack(sub_id, latest))]
    for seq, ev_topic, ev_payload in matched:
        frames.append(_build_zap_response(200, promise_id, _encode_event_push(seq, sub_id, ev_topic, ev_payload)))
    return 200, b"".join(struct.pack("<I", len(f)) + f for f in frames)


def _safe_send(conn: Any, data: bytes) -> bool:
    try:
        conn.sendall(data)
        return True
    except OSError:
        return False


def handle_zap_ws(fake: Any, conn: Any, sec_ws_key: str) -> None:
    """Handle `GET /v1/ws` binary ZAP v2 WebSocket (`0x0001` Auth, `0x0010` Subscribe, `0x0012` Ack, `0x0013` EventPush)."""
    accept = base64.b64encode(hashlib.sha1((sec_ws_key + _WS_GUID).encode("ascii")).digest()).decode("ascii")
    if not _safe_send(
        conn,
        (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        ).encode("ascii"),
    ):
        return
    with fake.lock:
        fake.zap_ws_streams_opened += 1

    who: dict[str, Any] | None = None
    expected_acks = 0
    got_acks = 0
    subs: dict[int, tuple[int, str]] = {}
    emitted_live = False

    while True:
        item = _ws_read_frame(conn)
        if item is None:
            return
        opcode, payload = item
        if opcode == 0x8:
            return
        if opcode == 0x9:
            if not _safe_send(conn, _ws_server_frame(0xA, payload)):
                return
            continue
        if opcode != 0x2:
            continue

        method, promise_id, cap, body = _parse_zap_request(payload)

        if method == 0x0001:
            tok = cap.decode("utf-8", "replace")
            status, who = _auth_token(fake, tok)
            if status != 200 or who is None:
                _safe_send(conn, _ws_server_frame(0x2, _build_zap_response(status, promise_id, b"invalid IAM bearer")))
                _safe_send(conn, _ws_server_frame(0x8, b""))
                return
            with fake.lock:
                fake.zap_auths.append({"org": who["org"], "subject": who["user"]})
                sess_id = len(fake.zap_auths)
            if not _safe_send(
                conn,
                _ws_server_frame(0x2, _build_zap_response(200, promise_id, _encode_auth_ack(sess_id, who["org"], who["user"]))),
            ):
                return
            continue

        if method == 0x0010:
            if who is None:
                tok = cap.decode("utf-8", "replace")
                status, who = _auth_token(fake, tok)
                if status != 200 or who is None:
                    _safe_send(conn, _ws_server_frame(0x2, _build_zap_response(status, promise_id, b"IAM bearer required")))
                    _safe_send(conn, _ws_server_frame(0x8, b""))
                    return
            ver, sub_id, cursor, tlen = struct.unpack_from("<BIQH", body, 0)
            assert ver == 1
            topic = body[15 : 15 + tlen].decode("utf-8")
            with fake.lock:
                fake.zap_subscribes.append({"sub_id": sub_id, "cursor": cursor, "topic": topic, "org": who["org"]})
                subs[sub_id] = (promise_id, topic)
                latest = max(fake.zap_seq, cursor)
            if not _safe_send(conn, _ws_server_frame(0x2, _build_zap_response(200, promise_id, _encode_sub_ack(sub_id, latest)))):
                return

            # Wait until both workflow.events and workflow.gpu are subscribed (or emit after gpu topic).
            if not emitted_live and (topic.endswith("workflow.gpu") or len(subs) >= 2):
                emitted_live = True
                hang_sec = fake.zap_hang_sec if fake.zap_hang_sec > 0 else fake.sse_hang_sec
                if hang_sec > 0:
                    time.sleep(hang_sec)
                    return

                ev_sub = next(((sid, pid, t) for sid, (pid, t) in subs.items() if t.endswith("workflow.events")), None)
                gpu_sub = next(((sid, pid, t) for sid, (pid, t) in subs.items() if t.endswith("workflow.gpu")), None)

                pushes: list[tuple[int, int, str, bytes]] = []
                with fake.lock:
                    pending = list(fake.workflow_jobs.items())
                    for (ns, jid), job in pending:
                        rid = job.get("runId") or jid
                        if fake.zap_emit_gpu_wake and gpu_sub is not None:
                            job["sse_completed"] = True
                            fake.zap_seq = max(fake.zap_seq, cursor) + 1
                            pushes.append(
                                (
                                    gpu_sub[1],
                                    gpu_sub[0],
                                    gpu_sub[2],
                                    encode_wf_wake_payload(1, ns, job["taskQueue"], jid),
                                )
                            )
                            continue
                        if ev_sub is None:
                            continue
                        if job["taskQueue"] in fake.busy_defer_queues:
                            job["deferCount"] = max(1, int(job.get("deferCount") or 0))
                            job["lastBusyReason"] = job.get("lastBusyReason") or "active_dev_session"
                            defer_ev = {
                                "kind": "activity.deferred",
                                "namespace": ns,
                                "workflow_id": jid,
                                "run_id": rid,
                                "data": {
                                    "deferCount": job["deferCount"],
                                    "lastBusyReason": job["lastBusyReason"],
                                },
                            }
                            fake.zap_seq = max(fake.zap_seq, cursor) + 1
                            pushes.append(
                                (ev_sub[1], ev_sub[0], ev_sub[2], json.dumps(defer_ev).encode("utf-8"))
                            )
                        job["sse_completed"] = True
                        comp_ev = {
                            "kind": "activity.completed",
                            "namespace": ns,
                            "workflow_id": jid,
                            "run_id": rid,
                            "data": {"status": "ACTIVITY_TASK_STATE_COMPLETED"},
                        }
                        fake.zap_seq = max(fake.zap_seq, cursor) + 1
                        pushes.append(
                            (ev_sub[1], ev_sub[0], ev_sub[2], json.dumps(comp_ev).encode("utf-8"))
                        )
                    seq_base = fake.zap_seq - len(pushes)

                expected_acks = len(pushes)
                for offset, (p_id, s_id, ev_topic, ev_payload) in enumerate(pushes, start=1):
                    if not _safe_send(
                        conn,
                        _ws_server_frame(
                            0x2,
                            _build_zap_response(200, p_id, _encode_event_push(seq_base + offset, s_id, ev_topic, ev_payload)),
                        ),
                    ):
                        return
                if expected_acks == 0:
                    _safe_send(conn, _ws_server_frame(0x8, b""))
                    return
            continue

        if method == 0x0012:
            ver, seq = struct.unpack_from("<BQ", body, 0)
            assert ver == 1
            with fake.lock:
                fake.zap_acks.append(seq)
            got_acks += 1
            if not _safe_send(conn, _ws_server_frame(0x2, _build_zap_response(200, promise_id, bytes([1, 1])))):
                return
            if expected_acks > 0 and got_acks >= expected_acks:
                _safe_send(conn, _ws_server_frame(0x8, b""))
                return
