"""``msg`` and the tool surface; mirrors hanzoai/mcp's rust/tests/test_msg.rs and test_parity.rs."""

import asyncio
import hashlib
import json
import os
import re
import stat
import subprocess
import sys

import pytest

from hanzo_mcp.server_enhanced import EnhancedFastMCP
from hanzo_mcp.tools import register_all_tools
from hanzo_mcp.tools import msg as m
from hanzo_mcp.tools.common.mode_loader import ModeLoader
from hanzo_mcp.tools.common.permissions import PermissionManager

SCHEMA = m.Path(m.__file__).parents[1] / "schema"


def peer(name, id, pid=None):
    return m.Peer(name, id, "claude", "here", pid or os.getpid(), "/tmp", "idle", 1)


def message(n, to):
    return m.Message(f"{1798761700000 + n}-{n:08x}", "alpha-claude", to, "x", n, "unknown")


def code(run):
    with pytest.raises(m.Refusal) as refused:
        run()
    return refused.value.code


@pytest.fixture
def store(tmp_path):
    return m.Store(tmp_path / "msg")


def test_an_address_cannot_name_a_path():
    for bad in ["", "../x", "a/b", ".hidden", "..", "A-b", "a b", "a@", "@host", "a@../h", "x\0y", "a-b\n"]:
        assert code(lambda: m.parse_address(bad)) == "INVALID_ARGS"
    assert m.parse_address("ENG-14") == m.Task("ENG-14")
    assert m.name_of("/w/Sky Fall", m.kind_of("claude-code@2.1")) == "sky-fall-claude"
    assert m.name_of("/", m.kind_of("")) == "root-agent"


def test_routing_refuses_what_it_cannot_deliver():
    live = [peer("a-claude", "00000001"), peer("a-claude", "00000002")]

    def refused(to):
        return code(lambda: m.route(m.parse_address(to), live, [], "here"))

    assert refused("a-claude") == "AMBIGUOUS"
    assert refused("c-claude") == "NOT_FOUND"
    assert refused("a-claude@elsewhere") == "UNREACHABLE"
    assert m.route(m.parse_address("00000002"), live, [], "here") == ("a-claude", "00000002")


def test_a_dead_recipient_leaves_the_list_and_its_mail_waits(store):
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    store.join(peer("b-agy", "00000003", child.pid))
    assert store.who() == []
    store.put("b-agy", message(1, "b-agy"))
    back = peer("b-agy", "00000004")
    store.join(back)
    # Waiting until marked delivered, so a result never written out loses nothing.
    assert len(store.waiting(back)[0]) == 1
    assert len(store.waiting(back)[0]) == 1
    store.delivered("b-agy", store.waiting(back)[0][0].id)
    assert store.waiting(back) == ([], 0)


def test_the_limits_hold_and_the_files_are_private(store):
    for n in range(100):
        store.put("b-agy", message(n, "b-agy"))
    assert code(lambda: store.put("b-agy", message(100, "b-agy"))) == "FULL"
    box = store.root / "box" / "b-agy"
    assert stat.S_IMODE(box.stat().st_mode) == 0o700
    assert stat.S_IMODE(next(box.glob("*.json")).stat().st_mode) == 0o600
    assert not m.is_body("x" * 16385)


def test_records_of_all_three_servers_are_read(store):
    me = peer("omega-agy", "0000000a")
    store.join(me)
    for server in ("rust", "typescript", "python"):
        text = (SCHEMA / "msg" / f"{server}.json").read_text(encoding="utf-8")
        (store.root / "box" / "omega-agy" / f"{json.loads(text)['messageId']}.json").write_text(text, encoding="utf-8")
    assert [x.from_ for x in store.waiting(me)[0]] == ["alpha-claude", "beta-agy", "gamma-dev"]


# Two sessions in two processes over one home.
SEND = """
import sys
from hanzo_mcp.tools.msg import seat
seat().join("antigravity")
print(seat().call({"to": sys.argv[1], "body": "hello"}))
"""


def test_two_processes_exchange_messages(tmp_path):
    store = m.Store(tmp_path / ".hanzo" / "msg")
    me = peer("alpha-claude", "0000000b")
    store.join(me)
    other = tmp_path / "beta"
    other.mkdir()
    env = {**os.environ, "HOME": str(tmp_path), "PYTHONPATH": os.pathsep.join(sys.path)}
    out = subprocess.run(
        [sys.executable, "-c", SEND, "alpha-claude"], cwd=other, env=env, capture_output=True, text=True, check=True
    )
    assert json.loads(out.stdout.strip().splitlines()[-1])["ok"] is True
    assert [x.body for x in store.waiting(me)[0]] == ["hello"]


def test_delivery_adds_a_block_bounded_and_waits_for_the_write(store):
    seat = m.Seat(store)
    me = seat.join("claude-code")
    for n in range(12):
        store.put(me.name, message(n, me.name))
    result = seat.deliver([m.TextContent(type="text", text='{"kept":1}')])
    assert result[0].text == '{"kept":1}'
    carried = json.loads(result[1].text)["msg"]
    assert (len(carried["messages"]), carried["more"]) == (10, 2)
    assert store.waiting(me)[1] == 2
    seat.written(result[1].text)
    assert len(store.waiting(me)[0]) == 2
    seat.leave()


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
