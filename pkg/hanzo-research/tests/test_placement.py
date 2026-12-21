from datetime import datetime, timedelta, timezone

import pytest

from conftest import HANZO
from hanzo_research import Research
from hanzo_research.errors import Invalid, Unavailable
from hanzo_research.placement import report, requirements

SHA = "1" * 64
DEVICE = "dev_" + "c" * 32
OTHER = "dev_" + "f" * 32


@pytest.fixture
def fleet(server, monkeypatch, tmp_path):
    client = Research(base=server.url, api_key=HANZO, repo=str(tmp_path))
    reports = {}
    for name, ident in [("first", DEVICE), ("second", OTHER)]:
        server.fake.devices.append(dict(id=ident, name=name, state="online", run_jobs=True))
        server.fake.fleet_workers.append(dict(
            id=name, hostname=name, status="online", busy=False, capabilities=["research.bench"],
        ))
        reports[name] = dict(
            eventId=343, eventType="ACTIVITY_TASK_HEARTBEAT", eventTime=datetime.now(timezone.utc).isoformat(),
            attributes={"details": dict(
                busy=False, active_research_runs=0, active_dev_sessions=0,
                placement=dict(device_id=ident, queue="gpu:" + ident, arch="arm64", backends=["CUDA", "CPU"],
                               gpu_count=1, available_gib=20, identity={"base_model_sha256": SHA}),
            )},
        )
    get = client.http.get
    def read(path, *args, **kwargs):
        prefix = "/v1/workflow/namespaces/fleet/activities/"
        if path.startswith(prefix):
            worker, _, tail = path.removeprefix(prefix).partition("/")
            beat = reports[worker]
            if path.endswith("/history?after=342&pageSize=1"):
                return {"events": [beat]}
            assert tail == worker
            return {"status": "ACTIVITY_TASK_STATE_STARTED", "historyLength": 343,
                    "lastHeartbeatTime": beat["eventTime"]}
        return get(path, *args, **kwargs)
    monkeypatch.setattr(client.http, "get", read)
    return client, reports


def run(client, command="bench", pool="first,second", **options):
    return client.orchestrate_across_machines(
        command, pool=pool, backend="CUDA", min_memory_gb=8.5, max_compute_seconds=60, **options
    )


def test_exact_identity_recheck_and_balancing(fleet, server):
    client, reports = fleet
    first = reports["first"]["attributes"]["details"]["placement"]
    first["identity"]["base_model_sha256"] = "2" * 64
    item = {"command": "eval", "required_arch": "aarch64", "required_identity": {"base_model_sha256": SHA}}
    job, = run(client, item, idempotency_key="session")
    assert job["taskQueue"] == "gpu:" + OTHER
    assert job["input"]["placement_device"] == OTHER
    assert job["input"]["memory_gb"] == 9
    assert job["input"]["when_idle_only"] and not job["input"]["allow_when_busy"]
    first["identity"]["base_model_sha256"] = SHA
    reports["second"]["attributes"]["details"]["busy"] = True
    attached, = run(client, item, idempotency_key="session")
    assert attached["id"] == job["id"] and attached["machine"] == OTHER and attached["deduplicated"]
    with pytest.raises(Invalid):
        run(client, dict(item, command="different"), idempotency_key="session")
    assert len(server.fake.workflow_jobs) == 1


def test_two_jobs_do_not_fan_out_or_overload(fleet):
    client, _ = fleet
    jobs = run(client, ["one", "two"])
    assert len(jobs) == 2
    assert {j["machine"] for j in jobs} == {DEVICE, OTHER}


@pytest.mark.parametrize("mismatch", [
    "stale", "future", "unknown", "busy", "offline", "absent", "headroom", "gpu", "backend", "queue",
    "arch", "checkpoint", "adapter", "unmeasured", "active", "wrong_device", "missing_busy", "no_heartbeat",
])
def test_no_shared_or_wrong_device_fallback(fleet, server, mismatch):
    client, reports = fleet
    beat = reports["first"]
    details = beat["attributes"]["details"]
    card = details["placement"]
    if mismatch in {"stale", "future"}:
        beat["eventTime"] = (datetime.now(timezone.utc) + timedelta(hours=-1 if mismatch == "stale" else 1)).isoformat()
    elif mismatch == "unknown":
        card["available_gib"] = None
    elif mismatch == "busy":
        details["busy"] = True
    elif mismatch == "offline":
        server.fake.fleet_workers[0]["status"] = "offline"
    elif mismatch == "absent":
        details.clear()
    elif mismatch == "headroom":
        card["available_gib"] = 8
    elif mismatch == "gpu":
        card["gpu_count"] = 0
    elif mismatch == "backend":
        card["backends"] = ["METAL"]
    elif mismatch == "queue":
        card["queue"] = "gpu-jobs"
    elif mismatch == "arch":
        card["arch"] = "amd64"
    elif mismatch == "checkpoint":
        card["identity"]["base_model_sha256"] = "2" * 64
    elif mismatch == "adapter":
        card["identity"]["adapter_sha256"] = "f" * 64
    elif mismatch == "unmeasured":
        card["identity"] = {"model_id": "alias"}
    elif mismatch == "active":
        details["active_research_runs"] = 1
    elif mismatch == "wrong_device":
        card["device_id"] = OTHER
    elif mismatch == "missing_busy":
        del details["busy"]
    elif mismatch == "no_heartbeat":
        beat["eventType"] = "ACTIVITY_TASK_SCHEDULED"
    with pytest.raises(Unavailable):
        run(client, {"command":"eval", "required_arch":"arm64", "required_identity":{"base_model_sha256":SHA}}, pool="first")
    assert not server.fake.workflow_jobs


@pytest.mark.parametrize("bad", [None, {}, {"weights_sha256": "0"*64}, {"config_sha256": "main"},
                                 {"model_id": "zen7"}, {"adapter_sha256": SHA}])
def test_bad_pins_rejected(bad):
    with pytest.raises(Invalid):
        requirements({"required_identity": bad}, "METAL", 1)


def test_target_resolution_requires_one_consented_device(fleet, server):
    client, _ = fleet
    row = server.fake.devices[-2]
    row["run_jobs"] = False
    with pytest.raises(Invalid, match="accepting jobs"):
        client.dispatch_task({"command": "inspect"}, target="first", dry_run=True)
    row["run_jobs"] = True
    server.fake.devices.append(dict(row, id="dev_" + "1"*32))
    with pytest.raises(Invalid, match="found 2"):
        client.dispatch_task({"command": "inspect"}, target="first", dry_run=True)
    server.fake.devices[-1]["state"] = "offline"
    job = client.dispatch_task({"command": "inspect"}, target="first", dry_run=True)
    assert job["taskQueue"] == "gpu:" + DEVICE
    assert not server.fake.workflow_jobs


def test_current_worker_beyond_first_page_and_previous_session(fleet, monkeypatch):
    client, beats = fleet
    beat = beats["first"]
    calls = []
    def read(path):
        calls.append(path)
        if len(calls) == 1:
            return {"status": "ACTIVITY_TASK_STATE_STARTED", "historyLength": 343,
                    "lastHeartbeatTime": beat["eventTime"]}
        return {"events": [beat]}
    monkeypatch.setattr(client.http, "get", read)
    assert report(client, "first") == beat["attributes"]["details"]
    root = "/v1/workflow/namespaces/fleet/activities/first/first"
    assert calls == [root, root + "/history?after=342&pageSize=1"]


@pytest.mark.parametrize("reason", ["ended", "empty", "wrong_id", "prior_time", "malformed", "missing"])
def test_mismatched_heartbeat_is_unavailable(fleet, monkeypatch, reason):
    client, beats = fleet
    beat = beats["first"]
    current = {"status": "ACTIVITY_TASK_STATE_STARTED", "historyLength": 343,
               "lastHeartbeatTime": beat["eventTime"]}
    events = [beat]
    if reason == "ended":
        current["status"] = "ACTIVITY_TASK_STATE_CANCELED"
    elif reason == "empty":
        current["historyLength"] = 0
    elif reason == "wrong_id":
        beat["eventId"] += 1
    elif reason == "prior_time":
        beat["eventTime"] = (datetime.now(timezone.utc) - timedelta(seconds=20)).isoformat()
    elif reason == "malformed":
        current["historyLength"] = True
    else:
        events.clear()
    monkeypatch.setattr(client.http, "get", lambda p: {"events": events} if "/history?" in p else current)
    assert report(client, "first") == {}


def test_fleet_node_owns_its_queue_when_desktop_has_the_same_name(fleet, server):
    client, reports = fleet
    desktop = server.fake.devices[-2]
    node = dict(desktop, id="dev_" + "a"*32, kind="node", fleet=True, owned=False)
    del node["run_jobs"]
    server.fake.devices.append(node)
    reports["first"]["attributes"]["details"]["placement"].update(
        device_id=node["id"], queue="gpu:" + node["id"]
    )
    job, = run(client, pool="first")
    assert job["taskQueue"] == "gpu:" + node["id"]
    direct = client.dispatch_task({"command": "inspect"}, target=desktop["id"], dry_run=True)
    assert direct["taskQueue"] == "gpu:" + desktop["id"]
    node["state"] = "offline"
    with pytest.raises(Unavailable):
        run(client, "new task", pool="first")
    assert len(server.fake.workflow_jobs) == 1


def test_a_stale_daemon_row_does_not_shadow_the_live_desktop(fleet, server):
    client, _ = fleet
    desktop = server.fake.devices[-2]
    stale = dict(desktop, id="dev_" + "b"*32, kind="node", fleet=True, owned=False, state="offline")
    del stale["run_jobs"]
    server.fake.devices.append(stale)
    job = client.dispatch_task({"command": "inspect"}, target="first", dry_run=True)
    assert job["taskQueue"] == "gpu:" + desktop["id"]
    stale["state"] = "online"
    job = client.dispatch_task({"command": "inspect"}, target="first", dry_run=True)
    assert job["taskQueue"] == "gpu:" + stale["id"]
    desktop["state"] = "offline"
    stale["state"] = "offline"
    job = client.dispatch_task({"command": "inspect"}, target="first", dry_run=True)
    assert job["taskQueue"] == "gpu:" + stale["id"]


def test_wrong_device_on_correctly_formed_queue(fleet, server):
    client, beats = fleet
    beats["first"]["attributes"]["details"]["placement"].update(device_id=OTHER, queue="gpu:"+OTHER)
    with pytest.raises(Unavailable):
        run(client, pool="first")
    assert not server.fake.workflow_jobs
