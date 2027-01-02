"""``who``, ``msg``, ``job`` and the tool surface; mirrors hanzoai/mcp's rust/tests/test_msg.rs and test_parity.rs."""

import asyncio
import base64
import hashlib
import json
import re
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from hanzo_mcp.server_enhanced import EnhancedFastMCP
from hanzo_mcp.tools import job as j
from hanzo_mcp.tools import msg as m
from hanzo_mcp.tools import register_all_tools
from hanzo_mcp.tools import who as w
from hanzo_mcp.tools.common.mode_loader import ModeLoader
from hanzo_mcp.tools.common.permissions import PermissionManager

SCHEMA = m.Path(m.__file__).parents[1] / "schema"
STATE = "ACTIVITY_TASK_STATE_"


class Cloud(BaseHTTPRequestHandler):
    """A stand-in for the bus and the queue: what the tools use of them, and no more."""

    streams: dict = {}
    tasks: dict = {}
    failing = 0
    lock = threading.Lock()

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.answer("GET", {})

    def do_POST(self):
        self.answer("POST", json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

    def answer(self, method, body):
        with Cloud.lock:
            if Cloud.failing:
                Cloud.failing -= 1
                status, out = 503, {}
            else:
                status, out = self.serve(method, urlsplit(self.path), body)
        raw = b"" if out is None else json.dumps(out).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def serve(self, method, url, body):
        part = url.path.split("/")
        if url.path == "/v1/mq/publish":
            stream = body["subject"].split(".")[0]
            if stream not in Cloud.streams:
                return 200, {"ok": True}
            kept, id = Cloud.streams[stream], body["headers"]["Nats-Msg-Id"]
            if all(x["id"] != id for x in kept):
                seq = (kept[-1]["sequence"] if kept else 0) + 1
                data = base64.b64encode(body["data"].encode()).decode()
                at = f"2027-01-01T00:00:00.{seq:09d}Z"
                kept.append({"id": id, "subject": body["subject"], "sequence": seq, "timestamp": at, "data": data})
            return 200, {"ok": True, "stream": stream}
        if url.path == "/v1/mq/stream":
            return 201, Cloud.streams.setdefault(body["name"], [])
        if url.path.startswith("/v1/mq/stream/"):
            kept = Cloud.streams.get(part[4])
            if kept is None:
                return 404, {"title": "Not Found"}
            if url.path.endswith("/purge"):
                same = [x for x in kept if x["subject"] == body["filter"]]
                drop = [x["sequence"] for x in same[: len(same) - body["keep"]]]
                Cloud.streams[part[4]] = [x for x in kept if x["sequence"] not in drop]
                return 200, {"purged": len(drop)}
            if url.path.endswith("/message"):
                query = {k: v[0] for k, v in parse_qs(url.query).items()}
                found = [x for x in kept if x["sequence"] >= int(query["seq"])]
                return 200, {"messages": found[: int(query["limit"])]}
            return 200, {"state": {"last_seq": kept[-1]["sequence"] if kept else 0}}
        if url.path == j.QUEUE and method == "GET":
            return 200, {"activities": list(Cloud.tasks.values()), "nextCursor": ""}
        if url.path == j.QUEUE:
            id = body["activityId"]
            Cloud.tasks[id] = {
                "execution": {"workflowId": id, "runId": id},
                "type": body["activityType"],
                "input": body["input"],
                "status": STATE + "SCHEDULED",
                "startTime": "2027-01-01T00:00:00Z",
            }
            return 200, Cloud.tasks[id]
        now = datetime.now(timezone.utc)
        if url.path == j.QUEUE + "/claim":
            task = Cloud.tasks[body["taskQueue"]]
            if task["status"] != STATE + "SCHEDULED":
                return 204, None
            until = (now + timedelta(hours=1)).isoformat()
            task.update(status=STATE + "STARTED", identity="person", leaseEpoch=1, leaseToken="t", leaseExpiry=until)
            return 200, task
        task, verb = Cloud.tasks[part[5]], part[7]
        if body["leaseToken"] != task.get("leaseToken"):
            return 409, {"error": "stale lease"}
        if verb == "complete":
            task.update(status=STATE + "COMPLETED", result=body["result"], closeTime=now.isoformat())
        if verb == "fail":
            task.update(status=STATE + "FAILED", failureCause=body["cause"], closeTime=now.isoformat())
        if verb == "release":
            task.update(status=STATE + "SCHEDULED", lastBusyReason=body["reason"])
        return 200, task


@pytest.fixture
def seat(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Cloud)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("HANZO_API_BASE", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("HANZO_API_KEY", "sk-test")
    Cloud.streams, Cloud.tasks, Cloud.failing = {}, {}, 0

    def make():
        m._HELD = ("", 0.0)
        s = m.Seat(0)
        s.connect("claude-code")
        return s

    yield make
    server.shutdown()


def messages(block):
    return json.loads(block)["msg"]["messages"]


def test_a_message_goes_first_and_again_until_it_was_written_out(seat):
    a, b = seat(), seat()
    to = b.join()
    assert to in [p.id for p in m.who()]
    assert json.loads(a.call({"to": to, "body": "hello"}))["data"] == {"from": a.join(), "to": to}
    assert json.loads(b.call({}))["data"] == {"self": to, "waiting": 1}
    cancelled = b.carry()
    b.fetch()
    text = b.carry()
    assert text == cancelled
    assert (messages(text)[0]["from"], messages(text)[0]["body"]) == (a.join(), "hello")
    b.written(json.dumps(text))
    assert json.loads(b.call({}))["data"]["waiting"] == 0
    assert b.carry() is None


def test_all_reaches_everyone_but_its_sender_and_one_failed_request_is_repeated(seat):
    a, b = seat(), seat()
    a.join(), b.join()
    Cloud.failing = 1
    assert json.loads(a.call({"to": "all", "body": "hi"}))["ok"] is True
    a.fetch(), b.fetch()
    assert a.carry() is None
    assert messages(b.carry())[0]["to"] == "all"


def test_limits_names_unicode_and_a_block_of_bounded_size(seat):
    assert json.loads(seat().call({"to": "all", "body": "x" * 6145}))["error"]["code"] == "INVALID_ARGS"
    assert json.loads(seat().call({"to": "nobody", "body": "x"}))["error"]["code"] == "NOT_FOUND"
    assert m.resolve("web", ["web-1", "api-1"]) == "web-1"
    assert m.resolve("person-0a1b2c3d", []) == "person-0a1b2c3d"
    with pytest.raises(m.Refusal, match="could be"):
        m.resolve("w", ["web-1", "w-2"])
    assert m.well_formed("a\ud800b") == "a\ufffdb"
    big = [m.Entry("me", n, f"t{n}", {"from": "x", "body": "x" * 3000}) for n in range(1, 6)]
    mail = m.block(big)
    assert (mail.mark, mail.next, json.loads(mail.text)["msg"]["more"]) == ("t2", 3, 3)
    assert m.put_first([], "x")[0].text == "x"
    assert json.loads(m.Seat().call({}))["ok"] is False, "a server with no one reader has no messages"


def test_a_job_has_one_holder_and_shares_nothing_it_touches(seat, monkeypatch):
    mine = seat()
    monkeypatch.setattr(m, "_SEAT", mine)
    me = mine.join()
    job = lambda **args: json.loads(j.answer(args))
    first = job(title="one", touches=["sql-2"])["data"]
    second = job(title="two", touches=["sql-2", "x"])["data"]
    assert (first["state"], first["from"]) == ("open", me)
    taken = job(id=first["id"], take=True)["data"]
    assert (taken["state"], taken["by"]) == ("taken", me)
    assert job(id=first["id"], take=True)["error"] == {"code": "CONFLICT", "message": f"{me} has it."}
    assert "touches sql-2" in job(id=second["id"], take=True)["error"]["message"]
    seen = json.loads(w.answer())["data"]
    assert (seen["self"], [p["jobs"] for p in seen["who"]]) == (me, [[first["id"]]])
    assert [x["state"] for x in job()["data"]["jobs"]] == ["taken", "open"]
    done = job(id=first["id"], result="done")["data"]
    assert (done["state"], done["by"], done["note"]) == ("done", me, "done")
    assert job(id=second["id"], take=True)["ok"] is True
    assert job(id=second["id"], back="later")["data"]["state"] == "open"
    assert job(id=second["id"], failed="x")["error"]["code"] == "CONFLICT"
    assert job(id="job-none", take=True)["error"]["code"] == "NOT_FOUND"


def test_a_job_whose_holder_cannot_be_written_down_goes_back(seat, monkeypatch):
    mine = seat()
    monkeypatch.setattr(m, "_SEAT", mine)
    mine.join()
    id = json.loads(j.answer({"title": "one"}))["data"]["id"]
    written = mine._renewed

    def refuse(_):
        raise m.Refusal("UNREACHABLE", "away")

    monkeypatch.setattr(mine, "_write_card", refuse)
    assert json.loads(j.answer({"id": id, "take": True}))["error"]["code"] == "UNREACHABLE"
    assert Cloud.tasks[id]["status"] == STATE + "SCHEDULED"
    assert (mine._jobs, mine._renewed < written) == ({}, True), "and the card is due again"


def test_a_lease_that_ran_out_holds_nothing():
    task = {
        "execution": {"workflowId": "a"},
        "input": {"title": "t", "touches": ["x"]},
        "status": STATE + "STARTED",
        "identity": "p",
        "leaseExpiry": "2027-01-01T01:00:00.123456789Z",
    }
    at = lambda minute: datetime(2027, 1, 1, 0, 0, tzinfo=timezone.utc) + timedelta(minutes=minute)
    before, after = j.view(task, [], at(59)), j.view(task, [], at(61))
    assert (before.state, after.state) == ("taken", "open")
    other = j.replace(after, id="b")
    assert j.clash(other, [before]) is before
    assert j.clash(other, [after]) is None


def test_a_job_request_is_one_thing():
    assert j.parse({}) == j.List()
    assert j.parse({"id": "job-1", "take": True}) == j.Take("job-1")
    assert j.parse({"id": "job-1", "back": "why"}) == j.End("job-1", "back", "why")
    bad = [{"id": "../x", "take": True}, {"id": "job-1"}, {"id": "job-1", "take": True, "result": "r"},
           {"take": True}, {"goal": "g"}]
    for args in bad:
        with pytest.raises(m.Refusal):
            j.parse(args)


def test_a_client_that_lists_the_tools_enters_the_directory(seat, monkeypatch):
    mine = m.Seat(0)
    monkeypatch.setattr("hanzo_mcp.tools.msg._SEAT", mine)
    server = EnhancedFastMCP("join")
    server._stdio = True
    client = type("C", (), {"clientInfo": type("I", (), {"name": "claude-code"})})
    context = type("X", (), {"session": type("S", (), {"client_params": client})})
    monkeypatch.setattr(server, "get_context", lambda: context)

    async def connect():
        await server.list_tools()
        await asyncio.gather(*server._running)

    asyncio.run(connect())
    assert mine.id and [p.id for p in m.who()] == [mine.id]
    assert server.instructions == m.SCHEMA["instructions"]


def test_the_definition_is_the_copy_of_hanzoai_mcp():
    for line in (SCHEMA / "SHA256").read_text().splitlines():
        digest, name = line.split()
        assert hashlib.sha256((SCHEMA / name).read_bytes()).hexdigest() == digest, name


def test_the_surface_is_the_one_defined(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in ("HANZO_MCP_ENABLED_TOOLS", "HANZO_MCP_MODE", "HANZO_MCP_LEGACY_SURFACE"):
        monkeypatch.delenv(name, raising=False)
    ModeLoader.initialize_modes()
    server = EnhancedFastMCP("parity")
    register_all_tools(server, PermissionManager())
    listed = {t.name: t for t in asyncio.run(server.list_tools())}

    for name in ("who", "msg", "job"):
        defined = json.loads((SCHEMA / f"{name}.json").read_text())
        assert listed[name].description == defined["description"]
        assert listed[name].inputSchema == defined["inputSchema"]

    schema = json.loads((SCHEMA / "tools.json").read_text())
    assert set(listed) == set(schema["order"]) - set(schema["absent"]["python"])
    wrong = []
    for name, tool in listed.items():
        want = schema["differs"]["python"].get(name) or schema["tools"][name]
        properties = tool.inputSchema.get("properties", {})
        actions = properties.get("action", {}).get("enum")
        if actions is None:
            told = re.search(r"\n\nActions: ([a-z_0-9, ]+)$", tool.description or "")
            actions = told.group(1).split(", ") if told else []
        got = {"actions": sorted(set(actions)), "params": sorted(k for k in properties if k != "action")}
        if got != {"actions": want["actions"], "params": want["params"]}:
            wrong.append(f'"{name}": {json.dumps(got)}')
    assert not wrong, "schema/tools.json differs from this server; it has:\n" + ",\n".join(wrong)
