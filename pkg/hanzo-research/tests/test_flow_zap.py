"""Tests for canonical binary ZAP v2 flow/GPU event streaming in `wait_gpu_job`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fake import Server, jwt as make_jwt
from conftest import HANZO
from fake_zap import encode_wf_wake_payload
from hanzo_research import Denied, Research, wire

PKG_ROOT = Path(__file__).resolve().parents[1]


def _client(server: Server, *, api_key: str = HANZO, org: str | None = None) -> Research:
    return Research(base=server.url, api_key=api_key, org=org, repo=str(PKG_ROOT))


def test_wait_gpu_job_zap_v2_auth_subscribe_ack_and_subjects(server: Server) -> None:
    client = _client(server)
    sub = client.dispatch_task({"command": "echo zap-live"}, target="dgx", job_id="zap-live-1")

    done = client.wait_gpu_job("zap-live-1", run_id=sub["runId"], timeout_sec=5.0)
    assert done["status"] == "ACTIVITY_TASK_STATE_COMPLETED"
    assert server.fake.zap_ws_streams_opened == 1
    assert server.fake.sse_streams_opened == 0
    assert server.fake.zap_auths == [{"org": "hanzo", "subject": "u-1"}]
    topics = [s["topic"] for s in server.fake.zap_subscribes]
    assert topics == ["t-hanzo-workflow.events", "t-hanzo-workflow.gpu"]
    assert len(server.fake.zap_acks) >= 1
    assert server.fake.zap_acks[-1] == server.fake.zap_seq


def test_wait_gpu_job_zap_http_cursor_replay_completes_without_ws(server: Server) -> None:
    client = _client(server, org="hanzo")
    sub = client.dispatch_task({"command": "echo replay-hit"}, target="dgx", job_id="zap-replay-1")
    job = server.fake.workflow_jobs[("runs", "zap-replay-1")]

    # Seed a durable replay event at seq=17 on t-hanzo-workflow.events (as if completed right after precheck).
    comp_payload = json.dumps(
        {
            "kind": "activity.completed",
            "namespace": "runs",
            "workflow_id": "zap-replay-1",
            "run_id": sub["runId"],
            "data": {"status": "ACTIVITY_TASK_STATE_COMPLETED"},
        }
    ).encode("utf-8")
    server.fake.zap_seq = 17
    server.fake.zap_replay_events.append((17, "t-hanzo-workflow.events", comp_payload))

    # Precheck is poll #1 (STARTED); POST /v1/zap replays seq=17 -> second GET is poll #2 (COMPLETED).
    done = client.wait_gpu_job("zap-replay-1", run_id=sub["runId"], timeout_sec=5.0)
    assert done["status"] == "ACTIVITY_TASK_STATE_COMPLETED"
    assert len(server.fake.zap_replays) == 1
    assert server.fake.zap_replays[0]["topic"] == "t-hanzo-workflow.events"
    assert server.fake.zap_replays[0]["cursor"] == 0
    assert server.fake.zap_ws_streams_opened == 0
    assert job["polls"] == 2


def test_wait_gpu_job_zap_durable_cursor_advances_from_replay_to_ws(server: Server) -> None:
    client = _client(server, org="hanzo")
    sub = client.dispatch_task({"command": "echo cursor-carry"}, target="dgx", job_id="zap-cursor-1")

    # Seed a non-terminal event at seq=41 so POST /v1/zap advances cursor to 41,
    # then /v1/ws MUST subscribe with cursor=41.
    defer_payload = json.dumps(
        {
            "kind": "activity.deferred",
            "namespace": "runs",
            "workflow_id": "zap-cursor-1",
            "run_id": sub["runId"],
            "data": {"deferCount": 2},
        }
    ).encode("utf-8")
    server.fake.zap_seq = 41
    server.fake.zap_replay_events.append((41, "t-hanzo-workflow.events", defer_payload))

    done = client.wait_gpu_job("zap-cursor-1", run_id=sub["runId"], timeout_sec=5.0)
    assert done["status"] == "ACTIVITY_TASK_STATE_COMPLETED"
    assert server.fake.zap_replays[0]["cursor"] == 0
    assert server.fake.zap_ws_streams_opened == 1
    assert all(s["cursor"] == 41 for s in server.fake.zap_subscribes)
    assert server.fake.zap_acks[-1] > 41


def test_wait_gpu_job_binary_workflow_gpu_wake_push(server: Server) -> None:
    client = _client(server, org="hanzo")
    sub = client.dispatch_task({"command": "echo gpu-wake"}, target="dgx", job_id="zap-wake-1")
    server.fake.zap_emit_gpu_wake = True

    done = client.wait_gpu_job("zap-wake-1", run_id=sub["runId"], timeout_sec=5.0)
    assert done["status"] == "ACTIVITY_TASK_STATE_COMPLETED"
    assert server.fake.zap_ws_streams_opened == 1
    assert server.fake.sse_streams_opened == 0
    assert len(server.fake.zap_acks) >= 1


def test_wait_gpu_job_legacy_sse_and_poll_fallbacks(server: Server) -> None:
    # 1. Server without /v1/zap or /v1/ws (404) falls back cleanly to legacy /v1/flow/events SSE.
    server.fake.zap_enabled = False
    client = _client(server)
    sub_sse = client.dispatch_task({"command": "echo legacy-sse"}, target="dgx", job_id="legacy-sse-1")
    done_sse = client.wait_gpu_job("legacy-sse-1", run_id=sub_sse["runId"], timeout_sec=5.0)
    assert done_sse["status"] == "ACTIVITY_TASK_STATE_COMPLETED"
    assert server.fake.sse_streams_opened == 1
    assert server.fake.zap_ws_streams_opened == 0

    # 2. Server without ZAP or SSE (all 404) falls back cleanly to bounded polling.
    server.fake.sse_enabled = False
    sub_poll = client.dispatch_task({"command": "echo legacy-poll"}, target="dgx", job_id="legacy-poll-1")
    done_poll = client.wait_gpu_job("legacy-poll-1", run_id=sub_poll["runId"], timeout_sec=5.0, poll_interval_sec=0.01)
    assert done_poll["status"] == "ACTIVITY_TASK_STATE_COMPLETED"


def test_wait_gpu_job_zap_401_refreshes_and_unrecoverable_raises_denied(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    stale = make_jwt({"sub": "z", "owner": "hanzo", "orgs": [{"org": "hanzo"}], "exp": 4102444800})
    client = _client(server, api_key=stale, org="hanzo")
    sub = client.dispatch_task({"command": "echo auth-fail"}, target="dgx", job_id="zap-auth-fail")
    server.fake.expired.add(stale)

    # Unrecoverable 401 when wire.token() returns no newer token -> raises Denied cleanly.
    monkeypatch.setattr(wire, "token", lambda: stale)
    with pytest.raises(Denied):
        client.wait_gpu_job("zap-auth-fail", run_id=sub["runId"], timeout_sec=5.0)

    # Recoverable 401 -> refreshes via wire.token() and completes over ZAP v2.
    monkeypatch.setattr(wire, "token", lambda: HANZO)
    done = client.wait_gpu_job("zap-auth-fail", run_id=sub["runId"], timeout_sec=5.0)
    assert done["status"] == "ACTIVITY_TASK_STATE_COMPLETED"
    assert client.http._token == HANZO
    assert encode_wf_wake_payload(1, "runs", "gpu:dgx", "x")[0] == 1
