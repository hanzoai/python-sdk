"""Local ZAP v2 binary HTTP (/v1/zap) and RFC 6455 binary WebSocket (/v1/ws) mock helpers."""

from __future__ import annotations

import json
import base64
import struct
import hashlib
from typing import Any, Dict, List, Tuple, Optional

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def build_zap_response(status: int, promise_id: int, body: bytes = b"") -> bytes:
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


def parse_zap_request(raw: bytes) -> Tuple[int, int, bytes, bytes]:
    assert raw[:4] == b"ZAP\x00"
    ver, flags, root, _total = struct.unpack_from("<HHII", raw, 4)
    assert ver == 2 and flags == (200 << 8)
    method, promise_id, _target, cap_rel, cap_len, pay_rel, pay_len = struct.unpack_from("<IIIIIII", raw, root)
    cap = raw[root + 12 + cap_rel : root + 12 + cap_rel + cap_len] if cap_len else b""
    payload = raw[root + 20 + pay_rel : root + 20 + pay_rel + pay_len] if pay_len else b""
    return method, promise_id, cap, payload


def encode_sub_ack(sub_id: int, latest_seq: int) -> bytes:
    return struct.pack("<BIQ", 1, sub_id, latest_seq)


def encode_event_push(seq: int, sub_id: int, topic: str, obj: Dict[str, Any]) -> bytes:
    tb = topic.encode("utf-8")
    pb = json.dumps(obj).encode("utf-8")
    return struct.pack("<IBQIH", 0x0013, 1, seq, sub_id, len(tb)) + tb + struct.pack("<I", len(pb)) + pb


def ws_server_frame(opcode: int, payload: bytes) -> bytes:
    n = len(payload)
    first = 0x80 | (opcode & 0x0F)
    if n < 126:
        return struct.pack("!BB", first, n) + payload
    if n < 65536:
        return struct.pack("!BBH", first, 126, n) + payload
    return struct.pack("!BBQ", first, 127, n) + payload


def _ws_read_exact(conn: Any, n: int) -> Optional[bytes]:
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


def ws_read_frame(conn: Any) -> Optional[Tuple[int, bytes]]:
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


def sample_zoo_events(org: str, topic: str, visibility: str) -> List[Tuple[int, str, Dict[str, Any]]]:
    return [
        (
            7,
            topic,
            {
                "event": "generation_updated",
                "org": org,
                "family": "zen",
                "species": "zen",
                "generation": "zen7",
                "visibility": visibility,
                "timestamp": "2026-12-28T00:00:01Z",
                "data": {"id": "zen7", "stage": "gating", "title": "Hanzo \u00d7 Zoo"},
            },
        ),
        (
            8,
            topic,
            {
                "event": "status_update",
                "org": org,
                "family": "zen",
                "species": "zen",
                "generation": "zen7",
                "visibility": visibility,
                "timestamp": "2026-12-28T00:00:02Z",
                "data": {"id": "upd_1", "title": "12/12 BF16 gate pass"},
            },
        ),
        (
            9,
            topic,
            {
                "event": "lease_claimed",
                "org": org,
                "family": "zen",
                "species": "zen",
                "generation": "zen7",
                "visibility": visibility,
                "timestamp": "2026-12-28T00:00:03Z",
                "data": {
                    "family": "zen",
                    "generation": "zen7",
                    "active": True,
                    "holder": "agent-1",
                    "fencing_token": 1,
                },
            },
        ),
        (
            10,
            topic,
            {
                "event": "lease_renewed",
                "org": org,
                "family": "zen",
                "species": "zen",
                "generation": "zen7",
                "visibility": visibility,
                "timestamp": "2026-12-28T00:00:04Z",
                "data": {
                    "family": "zen",
                    "generation": "zen7",
                    "active": True,
                    "holder": "agent-1",
                    "fencing_token": 1,
                },
            },
        ),
        (
            11,
            topic,
            {
                "event": "lease_released",
                "org": org,
                "family": "zen",
                "species": "zen",
                "generation": "zen7",
                "visibility": visibility,
                "timestamp": "2026-12-28T00:00:05Z",
                "data": {
                    "family": "zen",
                    "generation": "zen7",
                    "active": False,
                    "holder": "agent-1",
                    "fencing_token": 1,
                },
            },
        ),
        (
            12,
            topic,
            {
                "event": "audit_updated",
                "org": org,
                "family": "zen",
                "species": "zen",
                "generation": "zen7",
                "visibility": visibility,
                "timestamp": "2026-12-28T00:00:06Z",
                "data": {
                    "family": "zen",
                    "generation": "zen7",
                    "artifact_key": "ptq1_0:zenlm/zen7-mini-35b-a3b-gguf",
                    "status": "ready",
                    "sha_verified": True,
                },
            },
        ),
        (
            13,
            topic,
            {
                "event": "audit_confirmed",
                "org": org,
                "family": "zen",
                "species": "zen",
                "generation": "zen7",
                "visibility": visibility,
                "timestamp": "2026-12-28T00:00:07Z",
                "data": {
                    "family": "zen",
                    "generation": "zen7",
                    "artifact_key": "ptq1_0:zenlm/zen7-mini-35b-a3b-gguf",
                    "status": "confirmed",
                    "confirmed": True,
                },
            },
        ),
        (
            14,
            topic,
            {
                "event": "status_update",
                "org": org,
                "family": "kai",
                "species": "kai",
                "generation": "kai1",
                "visibility": visibility,
                "timestamp": "2026-12-28T00:00:08Z",
                "data": {"id": "upd_kai", "title": "Kai event"},
            },
        ),
    ]


def handle_mock_zap_http(raw_body: bytes, state: Any) -> Tuple[bytes, str]:
    rpc_method, promise_id, cap, body = parse_zap_request(raw_body)
    assert rpc_method == 0x0010
    ver, sub_id, cursor, tlen = struct.unpack_from("<BIQH", body, 0)
    assert ver == 1
    topic = body[15 : 15 + tlen].decode("utf-8")
    cap_str = cap.decode("utf-8")
    state.zap_subscribes.append(
        {"transport": "http", "sub_id": sub_id, "cursor": cursor, "topic": topic, "cap": cap_str}
    )
    if "t-forbidden-" in topic:
        err_body = json.dumps({"code": "forbidden", "detail": "private scope refused"}).encode("utf-8")
        return build_zap_response(403, promise_id, err_body), "req-403"
    if topic.endswith("-zoo.private") and cap_str not in ("tok-initial", "tok-fresh"):
        return build_zap_response(401, promise_id, b"IAM bearer required"), "req-401"
    if state.fail_auth_once and cap_str == "tok-initial":
        return build_zap_response(401, promise_id, b"token expired"), "req-401"
    vis = "private" if topic.endswith("-zoo.private") else "public"
    events = [e for e in sample_zoo_events("hanzo", topic, vis) if e[0] > cursor]
    latest = events[-1][0] if events else cursor
    frames = [build_zap_response(200, promise_id, encode_sub_ack(sub_id, latest))]
    for seq, ev_topic, ev_obj in events:
        frames.append(build_zap_response(200, promise_id, encode_event_push(seq, sub_id, ev_topic, ev_obj)))
    return b"".join(struct.pack("<I", len(f)) + f for f in frames), "req-py-zap"


def handle_mock_zap_ws(conn: Any, sec_ws_key: str, state: Any) -> None:
    accept = base64.b64encode(hashlib.sha1((sec_ws_key + _WS_GUID).encode("ascii")).digest()).decode("ascii")
    conn.sendall(
        (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        ).encode("ascii")
    )
    expected_acks = 0
    got_acks = 0
    while True:
        item = ws_read_frame(conn)
        if item is None:
            return
        opcode, payload = item
        if opcode == 0x8:
            return
        if opcode != 0x2:
            continue
        method, promise_id, cap, body = parse_zap_request(payload)
        if method == 0x0010:
            ver, sub_id, cursor, tlen = struct.unpack_from("<BIQH", body, 0)
            assert ver == 1
            topic = body[15 : 15 + tlen].decode("utf-8")
            cap_str = cap.decode("utf-8")
            state.zap_subscribes.append(
                {"transport": "ws", "sub_id": sub_id, "cursor": cursor, "topic": topic, "cap": cap_str}
            )
            if "t-forbidden-" in topic:
                err_body = json.dumps({"code": "forbidden", "detail": "private scope refused"}).encode("utf-8")
                conn.sendall(ws_server_frame(0x2, build_zap_response(403, promise_id, err_body)))
                conn.sendall(ws_server_frame(0x8, b""))
                return
            if topic.endswith("-zoo.private") and cap_str not in ("tok-initial", "tok-fresh"):
                conn.sendall(ws_server_frame(0x2, build_zap_response(401, promise_id, b"IAM bearer required")))
                conn.sendall(ws_server_frame(0x8, b""))
                return
            if state.fail_auth_once and cap_str == "tok-initial":
                conn.sendall(ws_server_frame(0x2, build_zap_response(401, promise_id, b"token expired")))
                conn.sendall(ws_server_frame(0x8, b""))
                return
            vis = "private" if topic.endswith("-zoo.private") else "public"
            events = [e for e in sample_zoo_events("hanzo", topic, vis) if e[0] > cursor]
            latest = events[-1][0] if events else cursor
            expected_acks = len(events)
            conn.sendall(ws_server_frame(0x2, build_zap_response(200, promise_id, encode_sub_ack(sub_id, latest))))
            for seq, ev_topic, ev_obj in events:
                conn.sendall(
                    ws_server_frame(
                        0x2, build_zap_response(200, promise_id, encode_event_push(seq, sub_id, ev_topic, ev_obj))
                    )
                )
            if expected_acks == 0:
                conn.sendall(ws_server_frame(0x8, b""))
                return
        elif method == 0x0012:
            ver, seq = struct.unpack_from("<BQ", body, 0)
            assert ver == 1
            state.ws_acks.append(seq)
            got_acks += 1
            conn.sendall(ws_server_frame(0x2, build_zap_response(200, promise_id, bytes([1, 1]))))
            if got_acks >= expected_acks:
                conn.sendall(ws_server_frame(0x8, b""))
                return
