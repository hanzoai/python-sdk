"""Zoo-specific ZAP v2 subject helpers re-exporting canonical :mod:`hanzoai.zap_v2`."""

from __future__ import annotations

from typing import Dict, Optional

from hanzoai.zap_v2 import (
    ZAP_ENDPOINT as ZOO_ZAP_ENDPOINT,
    ZAP_PROTOCOL as ZOO_ZAP_PROTOCOL,
    ZAP_METHOD_ACK as ZOO_ZAP_METHOD_ACK,
    ZAP_DEFAULT_ORG as ZOO_ZAP_DEFAULT_ORG,
    ZAP_METHOD_AUTH as ZOO_ZAP_METHOD_AUTH,
    ZAP_WS_ENDPOINT as ZOO_ZAP_WS_ENDPOINT,
    ZAP_CONTENT_TYPE as ZOO_ZAP_CONTENT_TYPE,
    ZAP_WIRE_VERSION as ZOO_ZAP_WIRE_VERSION,
    ZAP_METHOD_SUBSCRIBE as ZOO_ZAP_METHOD_SUBSCRIBE,
    ZAP_METHOD_EVENT_PUSH as ZOO_ZAP_METHOD_EVENT_PUSH,
    ZAP_METHOD_UNSUBSCRIBE as ZOO_ZAP_METHOD_UNSUBSCRIBE,
    ZapAuthAck,
    ZapResponse,
    ZapEventPush,
    ZapSubscribeAck,
    SyncBinaryWebSocket,
    AsyncBinaryWebSocket,
    ZapWebSocketUpgradeError,
    to_ws_base,
    encode_zap_ack,
    tenant_subject,
    parse_zap_frames,
    build_zap_request,
    is_zap_event_push,
    iter_zap_ws_pushes,
    parse_zap_response,
    aiter_zap_ws_pushes,
    decode_zap_auth_ack,
    strip_bearer_prefix,
    encode_zap_subscribe,
    decode_zap_event_push,
    encode_zap_unsubscribe,
    decode_zap_error_detail,
    decode_zap_subscribe_ack,
)

__all__ = [
    "ZOO_ZAP_PROTOCOL",
    "ZOO_ZAP_ENDPOINT",
    "ZOO_ZAP_WS_ENDPOINT",
    "ZOO_ZAP_CONTENT_TYPE",
    "ZOO_ZAP_DEFAULT_ORG",
    "ZOO_ZAP_WIRE_VERSION",
    "ZOO_ZAP_METHOD_AUTH",
    "ZOO_ZAP_METHOD_SUBSCRIBE",
    "ZOO_ZAP_METHOD_UNSUBSCRIBE",
    "ZOO_ZAP_METHOD_ACK",
    "ZOO_ZAP_METHOD_EVENT_PUSH",
    "ZapResponse",
    "ZapAuthAck",
    "ZapSubscribeAck",
    "ZapEventPush",
    "ZapWebSocketUpgradeError",
    "SyncBinaryWebSocket",
    "AsyncBinaryWebSocket",
    "resolve_zoo_org",
    "zoo_realtime_subjects",
    "zoo_subject",
    "matches_zoo_topic",
    "tenant_subject",
    "to_ws_base",
    "strip_bearer_prefix",
    "build_zap_request",
    "parse_zap_response",
    "decode_zap_auth_ack",
    "encode_zap_subscribe",
    "decode_zap_subscribe_ack",
    "encode_zap_unsubscribe",
    "encode_zap_ack",
    "is_zap_event_push",
    "decode_zap_event_push",
    "parse_zap_frames",
    "decode_zap_error_detail",
    "iter_zap_ws_pushes",
    "aiter_zap_ws_pushes",
]


def resolve_zoo_org(org: Optional[str]) -> str:
    trimmed = (org or "").strip()
    return trimmed if trimmed else ZOO_ZAP_DEFAULT_ORG


def zoo_realtime_subjects(org: Optional[str] = None) -> Dict[str, str]:
    resolved = resolve_zoo_org(org)
    return {
        "public": tenant_subject(resolved, "zoo.public"),
        "private": tenant_subject(resolved, "zoo.private"),
    }


def zoo_subject(org: Optional[str] = None, include_private: Optional[bool] = None) -> str:
    subjects = zoo_realtime_subjects(org)
    return subjects["private"] if include_private else subjects["public"]


def matches_zoo_topic(got: str, want: str) -> bool:
    """Cloud scopes the qualified subject to its organization and emits the bare topic."""
    return got == want or (got in ("zoo.public", "zoo.private") and want.endswith("-" + got))
