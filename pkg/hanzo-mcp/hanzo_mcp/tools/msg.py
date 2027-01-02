"""``msg``: messages between the agent sessions of one user on one computer.

``schema/msg.json`` is a copy of hanzoai/mcp's, which defines the tool, its limits and its
files; the Rust and TypeScript servers read and write the same ones. The local ZAP router
forwards only to a node that is on it and hanzod has no message route, so messages are
files, behind :class:`Store`.

What each part does not know: ``parse_address`` does not know who is running; ``route`` does
not know how a message is stored; :class:`Message` does not know whether it was read;
:class:`Store` does not know what a tool call or a task is.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import socket
import stat
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Callable, Literal, Optional, TypeVar, Union, final, override

from mcp.server.fastmcp import Context as MCPContext
from mcp.types import TextContent

from hanzo_mcp.tools.common.base import BaseTool

SCHEMA: dict[str, Any] = json.loads((Path(__file__).parents[1] / "schema" / "msg.json").read_text(encoding="utf-8"))
LIMITS: dict[str, int] = SCHEMA["limits"]


def _matcher(name: str) -> Callable[[object], bool]:
    rx = re.compile(SCHEMA["patterns"][name].strip("^$"))
    return lambda s: isinstance(s, str) and rx.fullmatch(s) is not None


is_name = _matcher("name")
is_id = _matcher("id")
is_host = _matcher("host")
is_task = _matcher("task")
is_message_id = _matcher("message")


def is_target(s: object) -> bool:
    return is_name(s) or is_id(s)


def is_body(s: object) -> bool:
    return isinstance(s, str) and 0 < len(s.encode("utf-8", "replace")) <= LIMITS["body"]


def _int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


class Refusal(Exception):
    """Why an operation did not happen: a code and one sentence."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Id:
    id: str


@dataclass(frozen=True)
class Name:
    name: str


@dataclass(frozen=True)
class At:
    name: str
    host: str


@dataclass(frozen=True)
class Task:
    """A task's key. Messages to one need the task engine."""

    key: str


Address = Union[Id, Name, At, Task]


def parse_address(s: str) -> Address:
    if is_task(s):
        return Task(s)
    if "@" in s:
        name, _, host = s.partition("@")
        if not is_host(host):
            raise Refusal("INVALID_ARGS", "that is not a host name.")
        if not is_name(name):
            raise Refusal("INVALID_ARGS", "that is not a session name.")
        return At(name, host)
    if is_id(s):
        return Id(s)
    if is_name(s):
        return Name(s)
    raise Refusal("INVALID_ARGS", "that is not a session name.")


@dataclass(frozen=True)
class Peer:
    """One session in the directory."""

    name: str
    id: str
    kind: str
    host: str
    pid: int
    cwd: str
    state: str  # "busy" | "idle"
    since: int


@dataclass(frozen=True)
class Message:
    """One message. It never changes once written."""

    id: str
    from_: str
    to: str
    body: str
    time: int
    mode: str  # "unknown": MCP tells a server nothing about how its client runs


def record(value: Union[Peer, Message]) -> dict[str, Any]:
    """The JSON object of a value. A message is an A2A 1.0 Message with one text part."""
    if isinstance(value, Peer):
        return asdict(value)
    return {
        "messageId": value.id,
        "role": "ROLE_AGENT",
        "parts": [{"text": value.body}],
        "metadata": {"from": value.from_, "to": value.to, "time": value.time, "mode": value.mode},
    }


def card(peer: Peer) -> dict[str, Any]:
    """A session as an A2A AgentCard. Pure."""
    shape = SCHEMA["card"]
    return {
        "name": peer.name,
        "description": peer.cwd,
        "version": shape["version"],
        "supportedInterfaces": [],
        "capabilities": {"extensions": [{"uri": shape["extension"], "params": record(peer)}]},
        "defaultInputModes": shape["modes"],
        "defaultOutputModes": shape["modes"],
        "skills": [],
    }


def peer_of(v: dict[str, Any]) -> Optional[Peer]:
    ok = (
        is_name(v.get("name")) and is_id(v.get("id")) and is_name(v.get("kind"))
        and isinstance(v.get("host"), str) and _int(v.get("pid")) and isinstance(v.get("cwd"), str)
        and v.get("state") in ("busy", "idle") and _int(v.get("since"))
    )
    if not ok:
        return None
    return Peer(v["name"], v["id"], v["kind"], v["host"], v["pid"], v["cwd"], v["state"], v["since"])


def message_of(v: dict[str, Any]) -> Optional[Message]:
    meta, parts = v.get("metadata"), v.get("parts")
    if not (isinstance(meta, dict) and isinstance(parts, list) and len(parts) == 1 and isinstance(parts[0], dict)):
        return None
    body = parts[0].get("text")
    ok = (
        is_message_id(v.get("messageId")) and v.get("role") == "ROLE_AGENT" and is_body(body)
        and is_target(meta.get("from")) and is_target(meta.get("to")) and _int(meta.get("time"))
        and meta.get("mode") == "unknown"
    )
    if not ok:
        return None
    return Message(v["messageId"], meta["from"], meta["to"], body, meta["time"], meta["mode"])


def route(address: Address, peers: Sequence[Peer], known: Sequence[str], host: str) -> tuple[str, str]:
    """The box a message goes in and the ``to`` it carries. Pure."""
    match address:
        case Id(id=wanted):
            for p in peers:
                if p.id == wanted:
                    return p.name, wanted
            raise Refusal("NOT_FOUND", f"no session has the id {wanted}.")
        case At(name=name, host=at) if at != host:
            raise Refusal("UNREACHABLE", f"{name}@{at} is on another machine, and only this one is reached today.")
        case Task(key=key):
            raise Refusal("UNREACHABLE", f"{key} is a task, and no task engine carries messages yet.")
        case At(name=name) | Name(name=name):
            pass
    live = [p for p in peers if p.name == name]
    if len(live) > 1:
        ids = ", ".join(f"{p.id} ({p.cwd})" for p in live)
        raise Refusal("AMBIGUOUS", f"{len(live)} sessions are named {name}; send to an id: {ids}.")
    if not live and name not in known:
        raise Refusal("NOT_FOUND", f"no session was ever named {name}; live: {', '.join(p.name for p in peers)}.")
    return name, name


def visible(to: str, me: Peer, peers: Sequence[Peer]) -> bool:
    """Whether ``me`` is to receive a message found in the box of its name."""
    return to in (me.name, me.id) or (is_id(to) and all(p.id != to for p in peers))


def _slug(s: str, limit: int) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).lstrip("-")[:limit].rstrip("-")


def kind_of(client: str) -> str:
    """What kind of program an MCP client is, from ``clientInfo.name``."""
    c = client.split("@")[0].lower()
    for part, kind in SCHEMA["kinds"]:
        if part in c:
            return kind
    return _slug(c, 12) or "agent"


def name_of(cwd: str, kind: str) -> str:
    """A session's name: its folder, then its program."""
    return f"{_slug(Path(cwd).name, 32) or 'root'}-{kind}"


def _now() -> int:
    return time.time_ns() // 1_000_000


def _message_id(at: int) -> str:
    return f"{at:013d}-{secrets.token_hex(4)}"


def alive(pid: int) -> bool:
    # On Windows signal 0 is CTRL_C_EVENT, so nothing is asked there and a killed session stays listed.
    if os.name == "nt":
        return True
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OverflowError):
        return True
    return True


def _secure(path: Path) -> None:
    """A folder only its owner reads. One that is a symlink is refused."""
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        pass
    if not stat.S_ISDIR(path.lstat().st_mode):
        raise Refusal("IO", f"the message store failed: {path} is not a folder.")
    path.chmod(0o700)


def _write(directory: Path, name: str, value: Union[Peer, Message]) -> None:
    """Write by create-then-rename, so a reader sees a whole record or none."""
    tmp = directory / f".{name}.{secrets.token_hex(4)}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(json.dumps(record(value), ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace"))
    os.replace(tmp, directory / name)


T = TypeVar("T")


def _read(path: Path, parse: Callable[[dict[str, Any]], Optional[T]]) -> Optional[T]:
    """A record, if the file is a plain file of sane size that parses."""
    try:
        meta = path.lstat()
        if not stat.S_ISREG(meta.st_mode) or meta.st_size > LIMITS["file"]:
            return None
        v = json.loads(path.read_bytes())
    except (OSError, ValueError, RecursionError):
        return None
    return parse(v) if isinstance(v, dict) else None


def _records(directory: Path) -> list[Path]:
    """The ``.json`` files of a folder, in name order."""
    try:
        return sorted(p for p in directory.iterdir() if p.suffix == ".json" and not p.name.startswith("."))
    except OSError:
        return []


class Store:
    """The directory and the boxes, as files under one root."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _dir(self, *parts: str) -> Path:
        self.root.parent.mkdir(parents=True, exist_ok=True)
        path = self.root
        _secure(path)
        for part in parts:
            path = path / part
            _secure(path)
        return path

    def join(self, peer: Peer) -> None:
        """Enter the directory, or rewrite this session's entry."""
        self._dir("box", peer.name)
        _write(self._dir("who"), f"{peer.id}.json", peer)

    def who(self) -> list[Peer]:
        """Every live session, by name then id. One that is gone is removed on the way."""
        peers = []
        for path in _records(self.root / "who"):
            peer = _read(path, peer_of)
            if peer is None:
                continue
            if alive(peer.pid):
                peers.append(peer)
            else:
                self.leave(peer)
        return sorted(peers, key=lambda p: (p.name, p.id))

    def leave(self, peer: Peer) -> None:
        """Take a session out of the directory."""
        try:
            (self.root / "who" / f"{peer.id}.json").unlink()
        except OSError:
            pass

    def known(self) -> list[str]:
        """Names that have had a box."""
        try:
            return [p.name for p in (self.root / "box").iterdir() if is_name(p.name)]
        except OSError:
            return []

    def put(self, name: str, message: Message) -> None:
        box = self._dir("box", name)
        if len(_records(box)) >= LIMITS["unread"]:
            raise Refusal("FULL", f"{name} has {LIMITS['unread']} unread messages already.")
        _write(box, f"{message.id}.json", message)
        self._prune(box / "seen")

    def take(self, me: Peer, every: bool) -> list[Message]:
        """Unread messages for ``me``, oldest first, marked read as taken; ``every`` adds read ones."""
        peers = self.who()
        box = self._dir("box", me.name)
        seen = self._dir("box", me.name, "seen")
        out: list[Message] = []
        if every:
            old = (_read(p, message_of) for p in _records(seen))
            out = [m for m in old if m is not None and visible(m.to, me, peers)][-LIMITS["page"]:]
        taken = 0
        for path in _records(box):
            if taken == LIMITS["page"]:
                break
            message = _read(path, message_of)
            if message is None or not visible(message.to, me, peers):
                continue
            try:
                os.rename(path, seen / path.name)  # the rename decides which of two readers got it
            except OSError:
                continue
            out.append(message)
            taken += 1
        self._prune(seen)
        return out

    def unread(self, me: Peer) -> int:
        found = [m for m in (_read(p, message_of) for p in _records(self.root / "box" / me.name)) if m]
        if not found:
            return 0
        peers = self.who()
        return sum(visible(m.to, me, peers) for m in found)

    def _prune(self, seen: Path) -> None:
        records = _records(seen)
        excess = len(records) - LIMITS["seen"]
        oldest = _now() - LIMITS["age"]
        for i, path in enumerate(records):
            stamp_ = path.name.split("-")[0]
            if i < excess or (stamp_.isdigit() and int(stamp_) < oldest):
                path.unlink(missing_ok=True)


class Seat:
    """This process's session: its entry in the directory and what it does with it."""

    def __init__(self, store: Store) -> None:
        self.store = store
        self.me: Optional[Peer] = None
        self.client = ""
        self._calls = 0

    def join(self, client: str = "") -> Peer:
        """Register this session, once. ``client`` is the MCP client's name."""
        self.client = self.client or client
        if self.me is None:
            cwd = os.getcwd()
            kind = kind_of(self.client)
            peer = Peer(
                name_of(cwd, kind), secrets.token_hex(4), kind,
                _slug(socket.gethostname().split(".")[0], 63) or "localhost",
                os.getpid(), cwd, "idle", _now(),
            )
            self.store.join(peer)
            self.me = peer
        return self.me

    def leave(self) -> None:
        me, self.me = self.me, None
        if me is not None:
            self.store.leave(me)

    def _running(self, change: int) -> None:
        self._calls = max(0, self._calls + change)
        state = "busy" if self._calls else "idle"
        if self.me is not None and self.me.state != state:
            self.me = replace(self.me, state=state)
            try:
                self.store.join(self.me)
            except (Refusal, OSError):
                pass  # presence is a hint; it must not fail the call it describes

    @contextmanager
    def busy(self) -> Iterator[None]:
        self._running(1)
        try:
            yield
        finally:
            self._running(-1)

    def unread(self) -> int:
        try:
            return self.store.unread(self.me) if self.me else 0
        except (Refusal, OSError):
            return 0

    def _act(self, args: dict[str, Any]) -> dict[str, Any]:
        def text(key: str) -> Optional[str]:
            v = args.get(key)
            return v if isinstance(v, str) else None

        me = self.join()
        match text("action"):
            case "who":
                peers = self.store.who()
                cursor = text("cursor") or ""
                start = int(cursor) if cursor.isdigit() else 0
                end = start + LIMITS["page"]
                out: dict[str, Any] = {"self": me.id, "who": [card(p) for p in peers[start:end]]}
                if end < len(peers):
                    out["cursor"] = str(end)
                return out
            case "send":
                address = parse_address(text("to") or "")
                body = text("body") or ""
                if not is_body(body):
                    raise Refusal("INVALID_ARGS", f"body must be 1 to {LIMITS['body']} bytes.")
                peers = self.store.who()
                box, to = route(address, peers, self.store.known(), me.host)
                shared = any(p.name == me.name and p.id != me.id for p in peers)
                at = _now()
                message = Message(
                    _message_id(at), me.id if shared else me.name, to, body, at, "unknown"
                )
                self.store.put(box, message)
                return {"messageId": message.id, "to": message.to, "from": message.from_}
            case "recv":
                found = self.store.take(me, args.get("all") is True)
                messages = [record(m) for m in found]
                for m in messages:
                    m["metadata"]["notice"] = SCHEMA["notice"]
                return {"messages": messages}
            case other:
                raise Refusal("INVALID_ARGS", f"msg: no verb `{other or ''}`. Verbs: who, send, recv")

    def call(self, args: dict[str, Any]) -> str:
        """One ``msg`` call, answered in the shared ``{ok,data,error,meta}`` envelope."""
        meta = {"tool": "msg", "action": args.get("action") or ""}
        try:
            body = {"ok": True, "data": self._act(args), "error": None, "meta": meta}
        except Refusal as r:
            body = {"ok": False, "data": None, "error": {"code": r.code, "message": r.message}, "meta": meta}
        except OSError as e:
            error = {"code": "IO", "message": f"the message store failed: {e}."}
            body = {"ok": False, "data": None, "error": error, "meta": meta}
        return json.dumps(body, ensure_ascii=False)


def stamp(content: list[Any], unread: int) -> list[Any]:
    """Say how many messages wait: in the ``meta`` of an envelope, else in a block of its own."""
    if not unread:
        return content
    if content and isinstance(content[0], TextContent):
        try:
            body = json.loads(content[0].text)
        except ValueError:
            body = None
        # Only an envelope is rewritten: other JSON with a `meta` is someone's data.
        if isinstance(body, dict) and isinstance(body.get("ok"), bool) and isinstance(body.get("meta"), dict):
            body["meta"]["unread"] = unread
            text = json.dumps(body, ensure_ascii=False)
            return [content[0].model_copy(update={"text": text}), *content[1:]]
    note = json.dumps({"meta": {"unread": unread}}, separators=(",", ":"))
    return [*content, TextContent(type="text", text=note)]


_SEAT: Optional[Seat] = None


def seat() -> Seat:
    """The seat of this process, under ``~/.hanzo/msg``."""
    global _SEAT
    if _SEAT is None:
        _SEAT = Seat(Store(Path.home() / ".hanzo" / "msg"))
    return _SEAT


@final
class MsgTool(BaseTool):
    """Messages between the agent sessions on this computer."""

    @property
    @override
    def name(self) -> str:
        return SCHEMA["name"]

    @property
    @override
    def description(self) -> str:
        return SCHEMA["description"]

    @override
    async def call(self, ctx: MCPContext, **params: Any) -> str:
        return seat().call(params)

    def register(self, mcp_server: Any) -> None:
        inst = self

        @mcp_server.tool(name="msg", description=self.description)
        async def msg(
            action: Literal["who", "send", "recv"],
            to: str = "",
            body: str = "",
            all: bool = False,
            cursor: str = "",
            ctx: MCPContext = None,
        ) -> str:
            return await inst.call(ctx, action=action, to=to, body=body, all=all, cursor=cursor)
