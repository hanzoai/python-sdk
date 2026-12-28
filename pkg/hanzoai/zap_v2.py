"""Zero-dependency ZAP v2 binary wire codec and RFC 6455 binary WebSocket client.

Matches ``hanzoai/cloud`` ``sdk/zap`` + ``zap-proto.io/go/rpc`` bit-for-bit:
  - Request envelope (44B header + cap + payload, little-endian)
  - Response envelope (36B header + body, little-endian)
  - Opcodes (``WireVersion = 1``):
      ``0x0001`` Auth        req: empty payload, IAM bearer in ``cap``
                             ack: ``[u8 1][u64 session_id][u16 org_len][org][u16 sub_len][subject]``
      ``0x0002`` Ping        ack: ``[u8 1][u64 server_ns]``
      ``0x0010`` Subscribe   req: ``[u8 1][u32 sub_id][u64 cursor_seq][u16 topic_len][topic]``
                             ack: ``[u8 1][u32 sub_id][u64 latest_seq]``
      ``0x0011`` Unsubscribe req: ``[u8 1][u32 sub_id]``
      ``0x0012`` Ack         req: ``[u8 1][u64 seq]``
      ``0x0013`` EventPush   ``[u32 0x0013][u8 1][u64 seq][u32 sub_id][u16 topic_len][topic][u32 payload_len][payload]``
"""

from __future__ import annotations

import os
import ssl
import json
import base64
import socket
import struct
import asyncio
import hashlib
from typing import Dict, List, Tuple, Callable, Optional, Sequence
from dataclasses import dataclass
from urllib.parse import urlparse
from collections.abc import Iterator, AsyncIterator

ZAP_PROTOCOL = "zap"
ZAP_ENDPOINT = "/v1/zap"
ZAP_WS_ENDPOINT = "/v1/ws"
ZAP_CONTENT_TYPE = "application/x-zap"
ZAP_DEFAULT_ORG = "hanzo"

ZAP_WIRE_VERSION = 1
ZAP_METHOD_AUTH = 0x0001
ZAP_METHOD_PING = 0x0002
ZAP_METHOD_TICKET = 0x0003
ZAP_METHOD_SUBSCRIBE = 0x0010
ZAP_METHOD_UNSUBSCRIBE = 0x0011
ZAP_METHOD_ACK = 0x0012
ZAP_METHOD_EVENT_PUSH = 0x0013

TOPIC_WORKFLOW_EVENTS = "workflow.events"
TOPIC_WORKFLOW_GPU = "workflow.gpu"

_ZAP_MAGIC = b"ZAP\x00"
_ZAP_VERSION_2 = 2
_ZAP_FLAGS_ROUTER = 200 << 8
_ZAP_HEADER_SIZE = 16
_ZAP_REQ_HEADER_SIZE = 44
_ZAP_RESP_HEADER_SIZE = 36
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class ZapWebSocketUpgradeError(OSError):
    """Raised when the HTTP/1.1 WebSocket upgrade to ``/v1/ws`` fails."""

    def __init__(self, status_code: int, status_line: str) -> None:
        self.status_code = status_code
        self.status_line = status_line
        super().__init__(f"zap ws upgrade failed: {status_line}")


@dataclass(frozen=True)
class ZapResponse:
    status: int
    promise_id: int
    body: bytes


@dataclass(frozen=True)
class ZapAuthAck:
    version: int
    session_id: int
    org: str
    subject: str


@dataclass(frozen=True)
class ZapSubscribeAck:
    version: int
    sub_id: int
    latest_seq: int


@dataclass(frozen=True)
class ZapEventPush:
    opcode: int
    version: int
    seq: int
    sub_id: int
    topic: str
    payload: bytes


@dataclass(frozen=True)
class WorkflowWakePush:
    """Decoded binary ``workflow.gpu`` wake event (``EncodeWfWakePushBin[4:]``)."""

    version: int
    reason: int
    namespace: str
    queue: str
    workflow_id: str


def tenant_subject(org: Optional[str], topic: str) -> str:
    """Return canonical physical subject ``t-<org>-<topic>`` when org is known, else bare topic."""
    clean_topic = topic.strip()
    if clean_topic.startswith("t-"):
        return clean_topic
    clean_org = (org or "").strip()
    if clean_org:
        return f"t-{clean_org}-{clean_topic}"
    return clean_topic


def to_ws_base(base: str) -> str:
    clean = base.rstrip("/")
    if clean.startswith("https://"):
        return "wss://" + clean[8:]
    if clean.startswith("http://"):
        return "ws://" + clean[7:]
    return clean


def strip_bearer_prefix(token: str) -> str:
    trimmed = token.strip()
    if len(trimmed) >= 7 and trimmed[:7].lower() == "bearer ":
        return trimmed[7:].strip()
    return trimmed


def build_zap_request(
    method: int,
    promise_id: int,
    *,
    target: int = 0,
    cap: bytes = b"",
    payload: bytes = b"",
) -> bytes:
    """Encode a ZAP v2 Router Request envelope (44B header + cap + payload, LE)."""
    cap_len = len(cap)
    pay_len = len(payload)
    total = _ZAP_REQ_HEADER_SIZE + cap_len + pay_len

    data_pos = _ZAP_REQ_HEADER_SIZE
    cap_rel = 0
    if cap_len > 0:
        cap_rel = data_pos - 28
        data_pos += cap_len
    pay_rel = 0
    if pay_len > 0:
        pay_rel = data_pos - 36

    header = struct.pack(
        "<4sHHIIIIIIIII",
        _ZAP_MAGIC,
        _ZAP_VERSION_2,
        _ZAP_FLAGS_ROUTER,
        _ZAP_HEADER_SIZE,
        total,
        method & 0xFFFFFFFF,
        promise_id & 0xFFFFFFFF,
        target & 0xFFFFFFFF,
        cap_rel,
        cap_len,
        pay_rel,
        pay_len,
    )
    return header + cap + payload


def parse_zap_response(raw: bytes) -> ZapResponse:
    """Decode a ZAP v2 Router Response envelope (36B header + body, LE)."""
    if len(raw) < _ZAP_RESP_HEADER_SIZE:
        raise ValueError("zap: truncated response envelope")
    if raw[:4] != _ZAP_MAGIC:
        raise ValueError("zap: invalid response magic")
    root = struct.unpack_from("<I", raw, 8)[0]
    if root + 20 > len(raw):
        raise ValueError("zap: invalid response root offset")
    status, promise_id, _reserved, body_rel, body_len = struct.unpack_from("<IIIII", raw, root)
    if body_len == 0:
        return ZapResponse(status=status, promise_id=promise_id, body=b"")
    body_start = root + 12 + body_rel
    if body_start + body_len > len(raw):
        raise ValueError("zap: response body out of bounds")
    return ZapResponse(status=status, promise_id=promise_id, body=bytes(raw[body_start : body_start + body_len]))


def decode_zap_auth_ack(raw: bytes) -> ZapAuthAck:
    """Decode Auth (0x0001) ack body: [u8 1][u64 session_id][u16 org_len][org][u16 sub_len][subject]."""
    if len(raw) < 13 or raw[0] != ZAP_WIRE_VERSION:
        raise ValueError("zap: invalid auth ack payload")
    ver, session_id, org_len = struct.unpack_from("<BQH", raw, 0)
    org_end = 11 + org_len
    if org_end + 2 > len(raw):
        raise ValueError("zap: truncated auth ack org")
    org = raw[11:org_end].decode("utf-8", "replace")
    sub_len = struct.unpack_from("<H", raw, org_end)[0]
    sub_start = org_end + 2
    if sub_start + sub_len > len(raw):
        raise ValueError("zap: truncated auth ack subject")
    subject = raw[sub_start : sub_start + sub_len].decode("utf-8", "replace")
    return ZapAuthAck(version=ver, session_id=session_id, org=org, subject=subject)


def encode_zap_subscribe(sub_id: int, cursor_seq: int, topic: str) -> bytes:
    """Encode opcode 0x0010 Subscribe: [u8 1][u32 sub_id][u64 cursor_seq][u16 topic_len][topic]."""
    topic_bytes = topic.encode("utf-8")[:0xFFFF]
    cursor = max(0, int(cursor_seq))
    return struct.pack("<BIQH", ZAP_WIRE_VERSION, sub_id & 0xFFFFFFFF, cursor, len(topic_bytes)) + topic_bytes


def decode_zap_subscribe_ack(raw: bytes) -> ZapSubscribeAck:
    """Decode Subscribe ack body: [u8 1][u32 sub_id][u64 latest_seq]."""
    if len(raw) < 13 or raw[0] != ZAP_WIRE_VERSION:
        raise ValueError("zap: invalid subscribe ack payload")
    ver, sub_id, latest_seq = struct.unpack_from("<BIQ", raw, 0)
    return ZapSubscribeAck(version=ver, sub_id=sub_id, latest_seq=latest_seq)


def encode_zap_unsubscribe(sub_id: int) -> bytes:
    """Encode opcode 0x0011 Unsubscribe: [u8 1][u32 sub_id]."""
    return struct.pack("<BI", ZAP_WIRE_VERSION, sub_id & 0xFFFFFFFF)


def encode_zap_ack(seq: int) -> bytes:
    """Encode opcode 0x0012 Ack: [u8 1][u64 seq]."""
    return struct.pack("<BQ", ZAP_WIRE_VERSION, max(0, int(seq)))


def is_zap_event_push(body: bytes) -> bool:
    return len(body) >= 23 and struct.unpack_from("<I", body, 0)[0] == ZAP_METHOD_EVENT_PUSH


def decode_zap_event_push(raw: bytes) -> ZapEventPush:
    """Decode opcode 0x0013 EventPush body."""
    if len(raw) < 23:
        raise ValueError("zap: truncated event push")
    opcode, version, seq, sub_id, topic_len = struct.unpack_from("<IBQIH", raw, 0)
    if opcode != ZAP_METHOD_EVENT_PUSH:
        raise ValueError(f"zap: unexpected push opcode 0x{opcode:x}")
    if version != ZAP_WIRE_VERSION:
        raise ValueError(f"zap: unsupported wire version {version}")
    topic_end = 19 + topic_len
    if topic_end + 4 > len(raw):
        raise ValueError("zap: truncated event push topic")
    topic = raw[19:topic_end].decode("utf-8", "replace")
    payload_len = struct.unpack_from("<I", raw, topic_end)[0]
    payload_start = topic_end + 4
    if payload_start + payload_len > len(raw):
        raise ValueError("zap: truncated event push payload")
    return ZapEventPush(
        opcode=opcode,
        version=version,
        seq=seq,
        sub_id=sub_id,
        topic=topic,
        payload=bytes(raw[payload_start : payload_start + payload_len]),
    )


def decode_workflow_wake_push(raw: bytes) -> WorkflowWakePush:
    """Decode binary ``workflow.gpu`` wake payload: [u8 ver=1][u8 reason][str ns][str queue][str wf_id]."""
    if len(raw) < 8 or raw[0] != ZAP_WIRE_VERSION:
        raise ValueError("zap: invalid workflow wake payload")
    ver, reason = raw[0], raw[1]
    off = 2
    fields: List[str] = []
    for _ in range(3):
        if off + 2 > len(raw):
            raise ValueError("zap: truncated workflow wake field length")
        slen = struct.unpack_from("<H", raw, off)[0]
        off += 2
        if off + slen > len(raw):
            raise ValueError("zap: truncated workflow wake field bytes")
        fields.append(raw[off : off + slen].decode("utf-8", "replace"))
        off += slen
    return WorkflowWakePush(version=ver, reason=reason, namespace=fields[0], queue=fields[1], workflow_id=fields[2])


def parse_zap_frames(raw: bytes) -> List[ZapResponse]:
    """Parse POST /v1/zap binary body: single raw ZAP envelope OR [u32 LE len][envelope]..."""
    if not raw:
        return []
    if len(raw) >= 4 and raw[:4] == _ZAP_MAGIC:
        return [parse_zap_response(raw)]
    out: List[ZapResponse] = []
    off = 0
    total = len(raw)
    while off < total:
        if off + 4 > total:
            raise ValueError("zap: truncated length prefix")
        frame_len = struct.unpack_from("<I", raw, off)[0]
        off += 4
        if frame_len == 0 or off + frame_len > total:
            raise ValueError("zap: truncated framed envelope")
        out.append(parse_zap_response(raw[off : off + frame_len]))
        off += frame_len
    return out


def decode_zap_error_detail(body: bytes, status: int) -> Tuple[str, str]:
    text_body = body.decode("utf-8", "replace").strip()
    if text_body.startswith("{"):
        try:
            parsed = json.loads(text_body)
            if isinstance(parsed, dict):
                code = str(parsed.get("code") or parsed.get("error") or "")
                detail = str(parsed.get("detail") or parsed.get("message") or text_body or f"HTTP {status}")
                return code, detail
        except ValueError:
            pass
    return "", text_body or f"HTTP {status}"


# ── Minimal pure-stdlib RFC 6455 binary WebSocket helpers ────────────────────


def _encode_ws_client_frame(opcode: int, payload: bytes) -> bytes:
    mask = os.urandom(4)
    n = len(payload)
    first = 0x80 | (opcode & 0x0F)
    if n < 126:
        hdr = struct.pack("!BB", first, 0x80 | n)
    elif n < 65536:
        hdr = struct.pack("!BBH", first, 0x80 | 126, n)
    else:
        hdr = struct.pack("!BBQ", first, 0x80 | 127, n)
    masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
    return hdr + mask + masked


def _build_ws_handshake(
    ws_url: str,
    extra_headers: Optional[Dict[str, str]] = None,
) -> Tuple[str, int, bool, str, bytes]:
    parsed = urlparse(ws_url)
    scheme = (parsed.scheme or "ws").lower()
    use_tls = scheme in ("wss", "https")
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if use_tls else 80)
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    host_hdr = host if (port in (80, 443)) else f"{host}:{port}"
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    expected_accept = base64.b64encode(hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()).decode("ascii")
    extra_lines = ""
    if extra_headers:
        for k, v in extra_headers.items():
            if k and v:
                extra_lines += f"{k}: {v}\r\n"
    req = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {host_hdr}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        f"{extra_lines}"
        "\r\n"
    ).encode("ascii")
    return host, port, use_tls, expected_accept, req


def _parse_http_status_code(status_line: str) -> int:
    parts = status_line.split()
    if len(parts) >= 2:
        try:
            return int(parts[1])
        except ValueError:
            return 0
    return 0


def _validate_ws_response(raw_headers: bytes, expected_accept: str) -> None:
    lines = raw_headers.decode("iso-8859-1", "replace").split("\r\n")
    status_line = lines[0] if lines else "empty response"
    code = _parse_http_status_code(status_line)
    if code != 101:
        raise ZapWebSocketUpgradeError(code, status_line)
    accept = ""
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            if k.strip().lower() == "sec-websocket-accept":
                accept = v.strip()
    if accept != expected_accept:
        raise ZapWebSocketUpgradeError(code, "Sec-WebSocket-Accept mismatch")


class SyncBinaryWebSocket:
    """Minimal blocking RFC 6455 binary WebSocket client using Python stdlib only."""

    def __init__(
        self,
        ws_url: str,
        *,
        timeout: Optional[float] = 30.0,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        host, port, use_tls, expected_accept, req = _build_ws_handshake(ws_url, extra_headers=extra_headers)
        raw_sock = socket.create_connection((host, port), timeout=timeout)
        if use_tls:
            ctx = ssl.create_default_context()
            raw_sock = ctx.wrap_socket(raw_sock, server_hostname=host)
        self._sock: socket.socket = raw_sock
        self._buf = bytearray()
        try:
            self._sock.sendall(req)
            hdr_end = -1
            while hdr_end == -1:
                chunk = self._sock.recv(4096)
                if not chunk:
                    raise OSError("zap ws closed during handshake")
                self._buf.extend(chunk)
                hdr_end = self._buf.find(b"\r\n\r\n")
                if len(self._buf) > 65536:
                    raise OSError("zap ws handshake headers too large")
            raw_headers = bytes(self._buf[:hdr_end])
            del self._buf[: hdr_end + 4]
            _validate_ws_response(raw_headers, expected_accept)
        except Exception:
            self.close()
            raise

    def _read_exact(self, n: int) -> Optional[bytes]:
        while len(self._buf) < n:
            chunk = self._sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                return None
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def send_binary(self, payload: bytes) -> None:
        self._sock.sendall(_encode_ws_client_frame(0x2, payload))

    def recv_binary(self) -> Optional[bytes]:
        fragments: List[bytes] = []
        while True:
            hdr = self._read_exact(2)
            if hdr is None:
                return None
            b0, b1 = hdr[0], hdr[1]
            fin = (b0 & 0x80) != 0
            opcode = b0 & 0x0F
            masked = (b1 & 0x80) != 0
            length = b1 & 0x7F
            if length == 126:
                ext = self._read_exact(2)
                if ext is None:
                    return None
                length = struct.unpack("!H", ext)[0]
            elif length == 127:
                ext = self._read_exact(8)
                if ext is None:
                    return None
                length = struct.unpack("!Q", ext)[0]
            mask = self._read_exact(4) if masked else None
            payload = self._read_exact(length) if length > 0 else b""
            if payload is None:
                return None
            if mask is not None:
                payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))

            if opcode == 0x8:  # Close
                return None
            if opcode == 0x9:  # Ping -> Pong
                try:
                    self._sock.sendall(_encode_ws_client_frame(0xA, payload))
                except OSError:
                    return None
                continue
            if opcode == 0xA:  # Pong
                continue
            if opcode in (0x2, 0x0):
                fragments.append(payload)
                if fin:
                    return b"".join(fragments)

    def close(self) -> None:
        try:
            self._sock.sendall(_encode_ws_client_frame(0x8, b""))
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass


class AsyncBinaryWebSocket:
    """Minimal asyncio RFC 6455 binary WebSocket client using Python stdlib only."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._reader = reader
        self._writer = writer

    @classmethod
    async def connect(
        cls,
        ws_url: str,
        *,
        timeout: Optional[float] = 30.0,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> "AsyncBinaryWebSocket":
        host, port, use_tls, expected_accept, req = _build_ws_handshake(ws_url, extra_headers=extra_headers)
        ssl_ctx = ssl.create_default_context() if use_tls else None
        conn_coro = asyncio.open_connection(host, port, ssl=ssl_ctx)
        reader, writer = await (asyncio.wait_for(conn_coro, timeout=timeout) if timeout else conn_coro)
        ws = cls(reader, writer)
        try:
            writer.write(req)
            await writer.drain()
            read_coro = reader.readuntil(b"\r\n\r\n")
            raw_hdr = await (asyncio.wait_for(read_coro, timeout=timeout) if timeout else read_coro)
            _validate_ws_response(raw_hdr[:-4], expected_accept)
        except Exception:
            await ws.close()
            raise
        return ws

    async def _read_exact(self, n: int) -> Optional[bytes]:
        try:
            return await self._reader.readexactly(n)
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            return None

    async def send_binary(self, payload: bytes) -> None:
        self._writer.write(_encode_ws_client_frame(0x2, payload))
        await self._writer.drain()

    async def recv_binary(self) -> Optional[bytes]:
        fragments: List[bytes] = []
        while True:
            hdr = await self._read_exact(2)
            if hdr is None:
                return None
            b0, b1 = hdr[0], hdr[1]
            fin = (b0 & 0x80) != 0
            opcode = b0 & 0x0F
            masked = (b1 & 0x80) != 0
            length = b1 & 0x7F
            if length == 126:
                ext = await self._read_exact(2)
                if ext is None:
                    return None
                length = struct.unpack("!H", ext)[0]
            elif length == 127:
                ext = await self._read_exact(8)
                if ext is None:
                    return None
                length = struct.unpack("!Q", ext)[0]
            mask = await self._read_exact(4) if masked else None
            payload = await self._read_exact(length) if length > 0 else b""
            if payload is None:
                return None
            if mask is not None:
                payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))

            if opcode == 0x8:
                return None
            if opcode == 0x9:
                try:
                    self._writer.write(_encode_ws_client_frame(0xA, payload))
                    await self._writer.drain()
                except OSError:
                    return None
                continue
            if opcode == 0xA:
                continue
            if opcode in (0x2, 0x0):
                fragments.append(payload)
                if fin:
                    return b"".join(fragments)

    async def close(self) -> None:
        try:
            self._writer.write(_encode_ws_client_frame(0x8, b""))
            await self._writer.drain()
        except Exception:
            pass
        try:
            self._writer.close()
            await self._writer.wait_closed()
        except Exception:
            pass


def _normalize_topics(topic_or_topics: str | Sequence[str], resolved_org: Optional[str]) -> List[str]:
    items = [topic_or_topics] if isinstance(topic_or_topics, str) else list(topic_or_topics)
    out: List[str] = []
    for item in items:
        t = tenant_subject(resolved_org, item) if resolved_org else item.strip()
        if t and t not in out:
            out.append(t)
    return out


def _checked_push(
    response: ZapResponse,
    topics: Sequence[str],
    matches_topic: Optional[Callable[[str, str], bool]],
    make_fault: Callable[[int, bytes], Exception],
) -> Optional[ZapEventPush]:
    """Check the subscription before buffering or acknowledging the event."""
    if not 200 <= response.status <= 299:
        raise make_fault(response.status, response.body)
    if not is_zap_event_push(response.body):
        return None
    push = decode_zap_event_push(response.body)
    if matches_topic is not None and (
        not 1 <= push.sub_id <= len(topics) or not matches_topic(push.topic, topics[push.sub_id - 1])
    ):
        raise make_fault(502, b"Unexpected ZAP subscription")
    return push


def _subscribe_ack(
    response: ZapResponse,
    promise: int,
    sub_id: int,
    make_fault: Callable[[int, bytes], Exception],
    on_ack: Optional[Callable[[ZapSubscribeAck], None]],
    *,
    strict: bool,
) -> bool:
    """Correlate replies, requiring typed acknowledgement for a bound subscription."""
    if response.promise_id != promise:
        if not strict:
            return False
        raise make_fault(502, b"Unexpected ZAP subscription promise")
    if strict or (on_ack is not None and len(response.body) >= 13):
        try:
            ack = decode_zap_subscribe_ack(response.body)
        except ValueError as exc:
            if not strict:
                raise
            raise make_fault(502, b"Invalid ZAP subscription acknowledgement") from exc
        if strict and ack.sub_id != sub_id:
            raise make_fault(502, b"Unexpected ZAP subscription acknowledgement")
        if on_ack is not None:
            on_ack(ack)
    return True


def iter_zap_ws_pushes(
    ws_url: str,
    topic: str | Sequence[str],
    cursor: int,
    get_cap: Callable[[bool], bytes],
    make_fault: Callable[[int, bytes], Exception],
    *,
    can_refresh: bool = False,
    timeout: Optional[float] = 30.0,
    auth_first: bool = False,
    on_auth_ack: Optional[Callable[[ZapAuthAck], None]] = None,
    on_subscribe_ack: Optional[Callable[[ZapSubscribeAck], None]] = None,
    matches_topic: Optional[Callable[[str, str], bool]] = None,
) -> Iterator[ZapEventPush]:
    """Open a sync binary WebSocket to ``/v1/ws``, optionally send ``0x0001`` Auth, subscribe, yield pushes, and send ``0x0012`` Ack."""

    def _open(refresh: bool) -> Tuple[SyncBinaryWebSocket, int, List[ZapEventPush], List[str]]:
        ws = SyncBinaryWebSocket(ws_url, timeout=timeout)
        buffered: List[ZapEventPush] = []
        promise = 1
        try:
            cap = get_cap(refresh)
            resolved_org: Optional[str] = None
            if auth_first:
                auth_promise = promise
                promise += 1
                ws.send_binary(build_zap_request(ZAP_METHOD_AUTH, auth_promise, cap=cap))
                first = ws.recv_binary()
                if first is None:
                    raise make_fault(0, b"ZAP WebSocket closed before auth ack")
                resp = parse_zap_response(first)
                if not 200 <= resp.status <= 299:
                    raise make_fault(resp.status, resp.body)
                if len(resp.body) >= 13 and resp.body[0] == ZAP_WIRE_VERSION:
                    auth_ack = decode_zap_auth_ack(resp.body)
                    resolved_org = auth_ack.org or None
                    if on_auth_ack is not None:
                        on_auth_ack(auth_ack)

            topics = _normalize_topics(topic, resolved_org)
            for idx, sub_topic in enumerate(topics, start=1):
                sub_promise = promise
                promise += 1
                sub_cap = b"" if auth_first else (cap if idx == 1 else b"")
                ws.send_binary(
                    build_zap_request(
                        ZAP_METHOD_SUBSCRIBE,
                        sub_promise,
                        cap=sub_cap,
                        payload=encode_zap_subscribe(idx, cursor, sub_topic),
                    )
                )
                while True:
                    raw = ws.recv_binary()
                    if raw is None:
                        raise make_fault(0, b"ZAP WebSocket closed before subscribe ack")
                    resp = parse_zap_response(raw)
                    event = _checked_push(resp, topics[:idx], matches_topic, make_fault)
                    if event is not None:
                        buffered.append(event)
                        continue
                    if _subscribe_ack(
                        resp, sub_promise, idx, make_fault, on_subscribe_ack, strict=matches_topic is not None
                    ):
                        break
            return ws, promise, buffered, topics
        except BaseException:
            ws.close()
            raise

    try:
        ws, next_promise, buffered, topics = _open(False)
    except Exception as exc:
        if getattr(exc, "status", None) in (401, 403) and can_refresh:
            ws, next_promise, buffered, topics = _open(True)
        else:
            raise

    try:
        for push in buffered:
            try:
                ws.send_binary(build_zap_request(ZAP_METHOD_ACK, next_promise, payload=encode_zap_ack(push.seq)))
                next_promise += 1
            except OSError:
                pass
            yield push
        while True:
            raw = ws.recv_binary()
            if raw is None:
                return
            resp = parse_zap_response(raw)
            event = _checked_push(resp, topics, matches_topic, make_fault)
            if event is not None:
                push = event
                try:
                    ws.send_binary(build_zap_request(ZAP_METHOD_ACK, next_promise, payload=encode_zap_ack(push.seq)))
                    next_promise += 1
                except OSError:
                    pass
                yield push
    finally:
        ws.close()


async def aiter_zap_ws_pushes(
    ws_url: str,
    topic: str | Sequence[str],
    cursor: int,
    get_cap: Callable[[bool], bytes],
    make_fault: Callable[[int, bytes], Exception],
    *,
    can_refresh: bool = False,
    timeout: Optional[float] = 30.0,
    auth_first: bool = False,
    on_auth_ack: Optional[Callable[[ZapAuthAck], None]] = None,
    on_subscribe_ack: Optional[Callable[[ZapSubscribeAck], None]] = None,
    matches_topic: Optional[Callable[[str, str], bool]] = None,
) -> AsyncIterator[ZapEventPush]:
    """Open an async binary WebSocket to ``/v1/ws``, optionally send ``0x0001`` Auth, subscribe, yield pushes, and send ``0x0012`` Ack."""

    async def _open(refresh: bool) -> Tuple[AsyncBinaryWebSocket, int, List[ZapEventPush], List[str]]:
        cap = await asyncio.to_thread(get_cap, refresh)
        ws = await AsyncBinaryWebSocket.connect(ws_url, timeout=timeout)
        buffered: List[ZapEventPush] = []
        promise = 1
        try:
            resolved_org: Optional[str] = None
            if auth_first:
                auth_promise = promise
                promise += 1
                await ws.send_binary(build_zap_request(ZAP_METHOD_AUTH, auth_promise, cap=cap))
                first = await ws.recv_binary()
                if first is None:
                    raise make_fault(0, b"ZAP WebSocket closed before auth ack")
                resp = parse_zap_response(first)
                if not 200 <= resp.status <= 299:
                    raise make_fault(resp.status, resp.body)
                if len(resp.body) >= 13 and resp.body[0] == ZAP_WIRE_VERSION:
                    auth_ack = decode_zap_auth_ack(resp.body)
                    resolved_org = auth_ack.org or None
                    if on_auth_ack is not None:
                        on_auth_ack(auth_ack)

            topics = _normalize_topics(topic, resolved_org)
            for idx, sub_topic in enumerate(topics, start=1):
                sub_promise = promise
                promise += 1
                sub_cap = b"" if auth_first else (cap if idx == 1 else b"")
                await ws.send_binary(
                    build_zap_request(
                        ZAP_METHOD_SUBSCRIBE,
                        sub_promise,
                        cap=sub_cap,
                        payload=encode_zap_subscribe(idx, cursor, sub_topic),
                    )
                )
                while True:
                    raw = await ws.recv_binary()
                    if raw is None:
                        raise make_fault(0, b"ZAP WebSocket closed before subscribe ack")
                    resp = parse_zap_response(raw)
                    event = _checked_push(resp, topics[:idx], matches_topic, make_fault)
                    if event is not None:
                        buffered.append(event)
                        continue
                    if _subscribe_ack(
                        resp, sub_promise, idx, make_fault, on_subscribe_ack, strict=matches_topic is not None
                    ):
                        break
            return ws, promise, buffered, topics
        except BaseException:
            await ws.close()
            raise

    try:
        ws, next_promise, buffered, topics = await _open(False)
    except Exception as exc:
        if getattr(exc, "status", None) in (401, 403) and can_refresh:
            ws, next_promise, buffered, topics = await _open(True)
        else:
            raise

    try:
        for push in buffered:
            try:
                await ws.send_binary(build_zap_request(ZAP_METHOD_ACK, next_promise, payload=encode_zap_ack(push.seq)))
                next_promise += 1
            except OSError:
                pass
            yield push
        while True:
            raw = await ws.recv_binary()
            if raw is None:
                return
            resp = parse_zap_response(raw)
            event = _checked_push(resp, topics, matches_topic, make_fault)
            if event is not None:
                push = event
                try:
                    await ws.send_binary(
                        build_zap_request(ZAP_METHOD_ACK, next_promise, payload=encode_zap_ack(push.seq))
                    )
                    next_promise += 1
                except OSError:
                    pass
                yield push
    finally:
        await ws.close()
