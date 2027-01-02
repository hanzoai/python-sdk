"""``msg`` and the tool surface; mirrors hanzoai/mcp's rust/tests/test_msg.rs and test_parity.rs."""

import asyncio
import hashlib
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from hanzo_mcp.server_enhanced import EnhancedFastMCP
from hanzo_mcp.tools import jobs as j
from hanzo_mcp.tools import msg as m
from hanzo_mcp.tools import register_all_tools
from hanzo_mcp.tools.common.mode_loader import ModeLoader
from hanzo_mcp.tools.common.permissions import PermissionManager

SCHEMA = m.Path(m.__file__).parents[1] / "schema"


class Cloud(BaseHTTPRequestHandler):
    mail: list = []
    sessions = 0
    down = False

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.reply({"who": [], "more": 0})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        out = {}
        if self.path == "/v1/msg/join":
            Cloud.sessions += 1
            out = {"id": f"s{Cloud.sessions}"}
        elif self.path == "/v1/msg/send" and not Cloud.down:
            message = {"messageId": body["messageId"], "parts": [{"text": body["body"]}]}
            Cloud.mail.append({"to": body["to"], "message": message, "acked": False})
            out = {"messageId": body["messageId"], "to": body["to"]}
        elif self.path == "/v1/msg/take":
            for x in Cloud.mail:
                x["acked"] = x["acked"] or x["message"]["messageId"] in body["ack"]
            found = [x["message"] for x in Cloud.mail if not x["acked"] and x["to"] == body["session"]]
            out = {"messages": found, "more": 0}
        self.reply(out)

    def reply(self, out):
        raw = json.dumps(out).encode()
        self.send_response(503 if Cloud.down else 200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def seat(monkeypatch, tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Cloud)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("HANZO_API_BASE", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("HANZO_API_KEY", "sk-test")
    Cloud.mail, Cloud.down = [], False

    def make(name):
        m._HELD = ("", 0.0)
        s = m.Seat(tmp_path / name, 0)
        s.connect("claude-code")
        return s

    yield make
    server.shutdown()


def test_delivery_is_acknowledged_with_the_next_ask(seat):
    a, b = seat("a"), seat("b")
    to = b.join()
    assert json.loads(a.call({"to": to, "body": "hello"}))["ok"] is True
    b.fetch(b.due())
    text, _ = b.carry()
    assert json.loads(text)["msg"]["messages"][0]["parts"][0]["text"] == "hello"
    b.written(text)
    assert Cloud.mail[0]["acked"] is False
    b.fetch(b.due())
    assert b.carry() is None
    assert Cloud.mail[0]["acked"] is True


def test_a_job_request_is_one_thing():
    assert j.parse({}) == j.List()
    assert j.parse({"id": "ENG-14", "take": True}) == j.Take("ENG-14")
    assert j.parse({"id": "ENG-14", "back": "why"}) == j.Done("ENG-14", "back", "why")
    bad = [{"id": "../x", "take": True}, {"id": "ENG-14"}, {"id": "ENG-14", "take": True, "result": "r"},
           {"take": True}, {"goal": "g"}]
    for args in bad:
        with pytest.raises(m.Refusal):
            j.parse(args)


def test_what_cannot_be_sent_waits_in_the_outbox(seat):
    a = seat("c")
    a.join()
    Cloud.down = True
    assert json.loads(a.call({"to": "s9", "body": "later"}))["data"]["queued"] is True
    Cloud.down = False
    a.call({"to": "s9", "body": "now"})
    assert [x["message"]["parts"][0]["text"] for x in Cloud.mail] == ["later", "now"]


def test_limits_unicode_and_a_block_of_bounded_size(seat):
    assert json.loads(seat("d").call({"to": "s1", "body": "x" * 6145}))["error"]["code"] == "INVALID_ARGS"
    assert m.well_formed("a\ud800b") == "a\ufffdb"
    big = [{"messageId": str(n), "parts": [{"text": "x" * 3000}]} for n in range(5)]
    assert m.block(big, 4)[1] == ["0", "1"]
    assert m.put_first([], "x")[0].text == "x"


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

    for name in ("msg", "jobs"):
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
