"""Protocol-only checks for the native Zoo subscriptions. No socket or IAM session."""

from __future__ import annotations

import struct

import pytest

from hanzoai import zap_v2, zoo_zap
from hanzoai.answer import Fault
from hanzoai.zoo_native import _zap_fault


def _push(topic: str, sub_id: int, status: int = 200) -> zap_v2.ZapResponse:
    raw = topic.encode()
    header = struct.pack("<IBQIH", zap_v2.ZAP_METHOD_EVENT_PUSH, zap_v2.ZAP_WIRE_VERSION, 0, sub_id, len(raw))
    return zap_v2.ZapResponse(status=status, promise_id=0, body=header + raw + struct.pack("<I", 0))


def test_native_exports_share_the_binary_transport() -> None:
    assert zoo_zap.iter_zap_ws_pushes is zap_v2.iter_zap_ws_pushes
    assert zoo_zap.aiter_zap_ws_pushes is zap_v2.aiter_zap_ws_pushes
    assert zoo_zap.parse_zap_response is zap_v2.parse_zap_response
    assert zoo_zap.build_zap_request is zap_v2.build_zap_request


@pytest.mark.parametrize("private", [False, True])
def test_bare_and_scoped_zoo_subjects(private: bool) -> None:
    expected = zoo_zap.zoo_subject("research-team", private)
    bare = "zoo.private" if private else "zoo.public"
    for topic in [bare, expected]:
        got = zap_v2._checked_push(_push(topic, 1), [expected], zoo_zap.matches_zoo_topic, _zap_fault)
        assert got is not None and got.sub_id == 1 and got.topic == topic
    for topic in [zoo_zap.zoo_subject("other", private), zoo_zap.zoo_subject("research-team", not private)]:
        with pytest.raises(Fault) as err:
            zap_v2._checked_push(_push(topic, 1), [expected], zoo_zap.matches_zoo_topic, _zap_fault)
        assert err.value.status == 502


@pytest.mark.parametrize(
    ("subject", "sid", "status", "expected"),
    [
        ("zoo.private", 1, 200, 502),
        ("workflow.gpu", 1, 200, 502),
        ("zoo.public", 0, 200, 502),
        ("zoo.public", 2, 200, 502),
        ("zoo.public", 1, 403, 403),
    ],
)
def test_failed_or_unrelated_event_is_refused(subject: str, sid: int, status: int, expected: int) -> None:
    topics = [zoo_zap.zoo_subject("research-team")]
    with pytest.raises(Fault) as err:
        zap_v2._checked_push(_push(subject, sid, status), topics, zoo_zap.matches_zoo_topic, _zap_fault)
    assert err.value.status == expected


def test_subscription_ack_is_bound_to_both_ids() -> None:
    raw = struct.pack("<BIQ", zap_v2.ZAP_WIRE_VERSION, 1, 0)
    response = zap_v2.ZapResponse(status=200, promise_id=2, body=raw)
    acks: list[zap_v2.ZapSubscribeAck] = []
    assert zap_v2._subscribe_ack(response, 2, 1, _zap_fault, acks.append, strict=True)
    assert acks == [zap_v2.decode_zap_subscribe_ack(raw)]
    for promise, subscription in [(1, 1), (2, 2)]:
        with pytest.raises(Fault) as err:
            zap_v2._subscribe_ack(response, promise, subscription, _zap_fault, acks.append, strict=True)
        assert err.value.status == 502
    assert len(acks) == 1


def test_bound_subscription_requires_typed_ack() -> None:
    empty = zap_v2.ZapResponse(status=200, promise_id=3, body=b"")
    with pytest.raises(Fault) as err:
        zap_v2._subscribe_ack(empty, 3, 1, _zap_fault, None, strict=True)
    assert err.value.status == 502


def test_unbound_listener_keeps_optional_ack_and_interleaved_replies() -> None:
    empty = zap_v2.ZapResponse(status=200, promise_id=3, body=b"")
    assert not zap_v2._subscribe_ack(empty, 2, 1, _zap_fault, None, strict=False)
    assert zap_v2._subscribe_ack(empty, 3, 1, _zap_fault, None, strict=False)
