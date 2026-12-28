"""Unit and wire-parity tests for the shared canonical :mod:`hanzoai.zap_v2` module."""

from __future__ import annotations

import json
import struct
import asyncio
import threading
from typing import Any
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

import pytest

from hanzoai import zap_v2, zoo_zap
from tests._zoo_zap_mock import (
    ws_read_frame,
    encode_sub_ack,
    ws_server_frame,
    encode_event_push,
    parse_zap_request,
    build_zap_response,
)


def _encode_auth_ack(sess_id: int, org: str, subject: str) -> bytes:
    ob = org.encode("utf-8")
    sb = subject.encode("utf-8")
    return struct.pack("<BQH", 1, sess_id, len(ob)) + ob + struct.pack("<H", len(sb)) + sb


def _encode_wf_wake(reason: int, ns: str, queue: str, wf_id: str) -> bytes:
    out = bytearray([1, reason & 0xFF])
    for s in (ns, queue, wf_id):
        b = s.encode("utf-8")
        out.extend(struct.pack("<H", len(b)))
        out.extend(b)
    return bytes(out)


def test_zap_v2_codec_and_zoo_reexports() -> None:
    # Single source of truth: zoo_zap re-exports zap_v2 functions directly.
    assert zoo_zap.build_zap_request is zap_v2.build_zap_request
    assert zoo_zap.parse_zap_response is zap_v2.parse_zap_response
    assert zoo_zap.iter_zap_ws_pushes is zap_v2.iter_zap_ws_pushes
    assert zoo_zap.aiter_zap_ws_pushes is zap_v2.aiter_zap_ws_pushes

    # tenant_subject framing
    assert zap_v2.tenant_subject("hanzo", "workflow.events") == "t-hanzo-workflow.events"
    assert zap_v2.tenant_subject("hanzo", "workflow.gpu") == "t-hanzo-workflow.gpu"
    assert zap_v2.tenant_subject(None, "workflow.events") == "workflow.events"
    assert zap_v2.tenant_subject("hanzo", "t-acme-workflow.gpu") == "t-acme-workflow.gpu"

    # 0x0001 Auth ack round-trip
    raw_auth = _encode_auth_ack(42, "hanzo", "usr_z")
    auth_ack = zap_v2.decode_zap_auth_ack(raw_auth)
    assert auth_ack == zap_v2.ZapAuthAck(version=1, session_id=42, org="hanzo", subject="usr_z")

    # 0x0011 Unsubscribe encoding
    assert zap_v2.encode_zap_unsubscribe(7) == struct.pack("<BI", 1, 7)

    # Binary workflow.gpu wake push decoding
    wake_raw = _encode_wf_wake(1, "runs", "gpu:dgx", "job-abc")
    wake = zap_v2.decode_workflow_wake_push(wake_raw)
    assert wake == zap_v2.WorkflowWakePush(version=1, reason=1, namespace="runs", queue="gpu:dgx", workflow_id="job-abc")


def test_zap_v2_ws_auth_first_multi_topic_and_upgrade_error() -> None:
    recorded: dict[str, Any] = {"auth": [], "subs": [], "acks": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass

        def do_GET(self) -> None:
            if self.path == "/v1/ws-missing":
                self.send_response(404)
                self.end_headers()
                return
            import base64
            import hashlib

            key = self.headers.get("Sec-WebSocket-Key") or ""
            accept = base64.b64encode(
                hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
            ).decode("ascii")
            self.connection.sendall(
                (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                ).encode("ascii")
            )
            self.close_connection = True
            seen_subs = 0
            while True:
                item = ws_read_frame(self.connection)
                if item is None:
                    return
                op, payload = item
                if op == 0x8:
                    return
                if op != 0x2:
                    continue
                method, pid, cap, body = parse_zap_request(payload)
                if method == zap_v2.ZAP_METHOD_AUTH:
                    recorded["auth"].append(cap.decode("utf-8"))
                    self.connection.sendall(
                        ws_server_frame(0x2, build_zap_response(200, pid, _encode_auth_ack(9, "acme", "z")))
                    )
                elif method == zap_v2.ZAP_METHOD_SUBSCRIBE:
                    ver, sub_id, cursor, tlen = struct.unpack_from("<BIQH", body, 0)
                    assert ver == 1
                    topic = body[15 : 15 + tlen].decode("utf-8")
                    recorded["subs"].append((sub_id, cursor, topic))
                    seen_subs += 1
                    self.connection.sendall(ws_server_frame(0x2, build_zap_response(200, pid, encode_sub_ack(sub_id, 50))))
                    if seen_subs == 2:
                        push = encode_event_push(51, 1, "t-acme-workflow.events", {"kind": "activity.completed", "id": "j1"})
                        self.connection.sendall(ws_server_frame(0x2, build_zap_response(200, pid, push)))
                elif method == zap_v2.ZAP_METHOD_ACK:
                    _, seq = struct.unpack_from("<BQ", body, 0)
                    recorded["acks"].append(seq)
                    self.connection.sendall(ws_server_frame(0x2, build_zap_response(200, pid, bytes([1, 1]))))
                    self.connection.sendall(ws_server_frame(0x8, b""))
                    return

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    ws_base = f"ws://127.0.0.1:{srv.server_address[1]}"
    try:
        # 1. Typed upgrade error exposes HTTP status code
        with pytest.raises(zap_v2.ZapWebSocketUpgradeError) as upg:
            zap_v2.SyncBinaryWebSocket(f"{ws_base}/v1/ws-missing", timeout=5.0)
        assert upg.value.status_code == 404

        # 2. Sync auth-first multi-topic subscribe qualifies bare topics via AuthAck.org
        auth_acks: list[zap_v2.ZapAuthAck] = []
        sub_acks: list[zap_v2.ZapSubscribeAck] = []
        pushes = list(
            zap_v2.iter_zap_ws_pushes(
                f"{ws_base}/v1/ws",
                ("workflow.events", "workflow.gpu"),
                45,
                lambda _refresh: b"tok-1",
                lambda st, body: RuntimeError(f"{st}:{body!r}"),
                auth_first=True,
                on_auth_ack=auth_acks.append,
                on_subscribe_ack=sub_acks.append,
                timeout=5.0,
            )
        )
        assert auth_acks == [zap_v2.ZapAuthAck(version=1, session_id=9, org="acme", subject="z")]
        assert [a.latest_seq for a in sub_acks] == [50, 50]
        assert recorded["auth"] == ["tok-1"]
        assert recorded["subs"] == [
            (1, 45, "t-acme-workflow.events"),
            (2, 45, "t-acme-workflow.gpu"),
        ]
        assert recorded["acks"] == [51]
        assert len(pushes) == 1
        assert pushes[0].seq == 51
        assert json.loads(pushes[0].payload.decode("utf-8"))["kind"] == "activity.completed"

        # 3. Async auth-first multi-topic subscribe parity
        recorded["auth"].clear()
        recorded["subs"].clear()
        recorded["acks"].clear()

        async def _run_async() -> list[zap_v2.ZapEventPush]:
            return [
                p
                async for p in zap_v2.aiter_zap_ws_pushes(
                    f"{ws_base}/v1/ws",
                    ("workflow.events", "workflow.gpu"),
                    49,
                    lambda _refresh: b"tok-2",
                    lambda st, body: RuntimeError(f"{st}:{body!r}"),
                    auth_first=True,
                    timeout=5.0,
                )
            ]

        apushes = asyncio.run(_run_async())
        assert len(apushes) == 1 and apushes[0].seq == 51
        assert recorded["auth"] == ["tok-2"]
        assert recorded["subs"] == [
            (1, 49, "t-acme-workflow.events"),
            (2, 49, "t-acme-workflow.gpu"),
        ]
        assert recorded["acks"] == [51]
    finally:
        srv.shutdown()
        srv.server_close()
