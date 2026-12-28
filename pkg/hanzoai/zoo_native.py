"""Explicit native Zoo subscriptions and replay on the existing IAM client."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Tuple, Mapping, Optional
from dataclasses import dataclass
from collections.abc import Iterator, AsyncIterator

from hanzoai.wire import text
from hanzoai.token import Token
from hanzoai.answer import Fault
from hanzoai.zoo_zap import (
    ZOO_ZAP_ENDPOINT,
    ZOO_ZAP_PROTOCOL,
    ZOO_ZAP_WS_ENDPOINT,
    ZOO_ZAP_CONTENT_TYPE,
    ZOO_ZAP_METHOD_SUBSCRIBE,
    ZapEventPush,
    to_ws_base,
    zoo_subject,
    parse_zap_frames,
    build_zap_request,
    is_zap_event_push,
    matches_zoo_topic,
    iter_zap_ws_pushes,
    aiter_zap_ws_pushes,
    strip_bearer_prefix,
    encode_zap_subscribe,
    decode_zap_event_push,
    zoo_realtime_subjects,
    decode_zap_error_detail,
    decode_zap_subscribe_ack,
)
from hanzoai.zoo_records import ZooStreamEvent, ZooRealtimeSubjects

if TYPE_CHECKING:
    from hanzoai.client import Client


@dataclass(frozen=True)
class ZooRealtimeConfig:
    """Resolved native endpoints for the configured client."""

    protocol: str
    endpoint: str
    ws_endpoint: str
    subjects: ZooRealtimeSubjects


@dataclass(frozen=True)
class ZooZapEvent(ZooStreamEvent):
    """One native EventPush, with the sequence and origin of its subscription."""

    seq: int = 0
    topic: str = ""
    org: str = ""
    family: str = ""
    species: str = ""
    generation: str = ""
    visibility: str = ""
    timestamp: str = ""

    @classmethod
    def from_zap_push(cls, push: ZapEventPush) -> "ZooZapEvent":
        raw_data = push.payload.decode("utf-8", "replace")
        parsed: Any = None
        if raw_data:
            try:
                parsed = json.loads(raw_data)
            except ValueError:
                parsed = raw_data
        if isinstance(parsed, Mapping):
            return cls(
                seq=push.seq,
                topic=push.topic,
                event=text(parsed, "event") or "message",
                org=text(parsed, "org"),
                family=text(parsed, "family"),
                species=text(parsed, "species"),
                generation=text(parsed, "generation"),
                visibility=text(parsed, "visibility"),
                timestamp=text(parsed, "timestamp"),
                data=parsed.get("data") if "data" in parsed else dict(parsed),
                raw_data=raw_data,
            )
        return cls(seq=push.seq, topic=push.topic, event="message", data=parsed, raw_data=raw_data)


@dataclass(frozen=True)
class ZooReplayOut:
    """Response from ``subscribe_replay()`` over binary ``POST /v1/zap``."""

    sub_id: int = 0
    latest_seq: int = 0
    topic: str = ""
    events: Tuple[ZooZapEvent, ...] = ()


def _has_credentials(client: "Client") -> bool:
    cred = getattr(client, "credential", None)
    if cred is None:
        return False
    if isinstance(cred, Token):
        return bool(cred.id and cred.secret)
    return True


def _matches_event_filter(
    ev: ZooZapEvent,
    species: Optional[str],
    family: Optional[str],
) -> bool:
    if species and ev.species and ev.species.lower() != species.lower():
        return False
    if family and ev.family and ev.family.lower() != family.lower():
        return False
    return True


def _zap_fault(status: int, body: bytes, request: str = "") -> Fault:
    code, detail = decode_zap_error_detail(body, status)
    return Fault(status, code=code, reason=detail, request=request)


class NativeZoo:
    """Native ZAP operations for the Zoo application client."""

    client: Client

    def _zap_cap(self, *, include_private: Optional[bool], refresh: bool = False) -> bytes:
        if not include_private:
            return b""
        if not _has_credentials(self.client):
            raise Fault(401, "unauthenticated", "Private Zoo events require IAM authorization")
        if refresh:
            self.client.credential.invalidate()
        tok = self.client.credential.token()
        cap = strip_bearer_prefix(tok).encode("utf-8") if tok else b""
        if not cap:
            raise Fault(401, "unauthenticated", "Private Zoo events require IAM authorization")
        return cap

    def _post_zap_raw(self, payload: bytes) -> tuple[int, bytes, str]:
        url = f"{self.client.base}{ZOO_ZAP_ENDPOINT}"
        resp = self.client.rest_client.pool_manager.request(
            "POST",
            url,
            body=payload,
            redirect=False,
            headers={
                "Content-Type": ZOO_ZAP_CONTENT_TYPE,
                "Accept": ZOO_ZAP_CONTENT_TYPE,
            },
        )
        req_id = resp.headers.get("x-request-id", "") if hasattr(resp, "headers") else ""
        return int(resp.status), bytes(resp.data or b""), req_id

    def realtime_config(self, org: Optional[str] = None) -> ZooRealtimeConfig:
        """Canonical ZAP v2 realtime endpoints and public/private subjects."""
        subjects = zoo_realtime_subjects(org)
        base = self.client.base.rstrip("/")
        return ZooRealtimeConfig(
            protocol=ZOO_ZAP_PROTOCOL,
            endpoint=f"{base}{ZOO_ZAP_ENDPOINT}",
            ws_endpoint=f"{to_ws_base(base)}{ZOO_ZAP_WS_ENDPOINT}",
            subjects=ZooRealtimeSubjects(public=subjects["public"], private=subjects["private"]),
        )

    def subscribe_replay(
        self,
        *,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
        cursor: int = 0,
        species: Optional[str] = None,
        family: Optional[str] = None,
    ) -> ZooReplayOut:
        """Replay missed Zoo events from ``cursor`` over binary ``POST /v1/zap`` (opcode ``0x0010``)."""
        topic = zoo_subject(org, include_private)
        sub_id = 1
        promise_id = 1

        def _send(refresh: bool) -> tuple[int, bytes, str]:
            cap = self._zap_cap(include_private=include_private, refresh=refresh)
            req_env = build_zap_request(
                ZOO_ZAP_METHOD_SUBSCRIBE,
                promise_id,
                cap=cap,
                payload=encode_zap_subscribe(sub_id, cursor, topic),
            )
            return self._post_zap_raw(req_env)

        status, raw, req_id = _send(False)
        if status == 401 and include_private and _has_credentials(self.client):
            status, raw, req_id = _send(True)
        if not 200 <= status <= 299:
            raise _zap_fault(status, raw, req_id)

        frames = parse_zap_frames(raw)
        if len(frames) == 1 and frames[0].status == 401 and include_private and _has_credentials(self.client):
            status, raw, req_id = _send(True)
            if not 200 <= status <= 299:
                raise _zap_fault(status, raw, req_id)
            frames = parse_zap_frames(raw)

        ack_sub_id = None
        latest_seq = 0
        events: list[ZooZapEvent] = []
        for frame in frames:
            if not 200 <= frame.status <= 299:
                raise _zap_fault(frame.status, frame.body, req_id)
            if is_zap_event_push(frame.body):
                push = decode_zap_event_push(frame.body)
                if not matches_zoo_topic(push.topic, topic) or push.sub_id != sub_id:
                    raise Fault(502, "invalid_response", "Unexpected Zoo subscription")
                ev = ZooZapEvent.from_zap_push(push)
                if _matches_event_filter(ev, species, family):
                    events.append(ev)
                if push.seq > latest_seq:
                    latest_seq = push.seq
            elif frame.promise_id == promise_id and len(frame.body) >= 13:
                ack = decode_zap_subscribe_ack(frame.body)
                if ack_sub_id is not None or ack.sub_id != sub_id:
                    raise Fault(502, "invalid_response", "Invalid Zoo subscription acknowledgement")
                ack_sub_id = ack.sub_id
                latest_seq = max(latest_seq, ack.latest_seq)
        if ack_sub_id != sub_id:
            raise Fault(502, "invalid_response", "Missing Zoo subscription acknowledgement")
        return ZooReplayOut(sub_id=ack_sub_id, latest_seq=latest_seq, topic=topic, events=tuple(events))

    def stream_zap(
        self,
        *,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
        cursor: int = 0,
        species: Optional[str] = None,
        family: Optional[str] = None,
        timeout: Optional[float] = 30.0,
    ) -> Iterator[ZooZapEvent]:
        """Live binary WebSocket ZAP v2 stream on ``/v1/ws`` (``0x0010``/``0x0013``/``0x0012``)."""
        cfg = self.realtime_config(org)
        topic = cfg.subjects.private if include_private else cfg.subjects.public
        for push in iter_zap_ws_pushes(
            cfg.ws_endpoint,
            topic,
            cursor,
            lambda refresh: self._zap_cap(include_private=include_private, refresh=refresh),
            lambda st, body: _zap_fault(st, body),
            can_refresh=bool(include_private and _has_credentials(self.client)),
            matches_topic=matches_zoo_topic,
            timeout=timeout,
        ):
            ev = ZooZapEvent.from_zap_push(push)
            if _matches_event_filter(ev, species, family):
                yield ev

    async def astream_zap(
        self,
        *,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
        cursor: int = 0,
        species: Optional[str] = None,
        family: Optional[str] = None,
        timeout: Optional[float] = 30.0,
    ) -> AsyncIterator[ZooZapEvent]:
        """Async live binary WebSocket ZAP v2 stream on ``/v1/ws`` (``0x0010``/``0x0013``/``0x0012``)."""
        cfg = self.realtime_config(org)
        topic = cfg.subjects.private if include_private else cfg.subjects.public
        async for push in aiter_zap_ws_pushes(
            cfg.ws_endpoint,
            topic,
            cursor,
            lambda refresh: self._zap_cap(include_private=include_private, refresh=refresh),
            lambda st, body: _zap_fault(st, body),
            can_refresh=bool(include_private and _has_credentials(self.client)),
            matches_topic=matches_zoo_topic,
            timeout=timeout,
        ):
            ev = ZooZapEvent.from_zap_push(push)
            if _matches_event_filter(ev, species, family):
                yield ev
