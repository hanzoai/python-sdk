"""``msg``: messages between the agents of one organization, on Hanzo Cloud's bus (``/v1/mq``).

``schema/msg.json`` is a copy of hanzoai/mcp's, which defines the tool, its limits and its two
streams; the Rust and TypeScript servers do the same. ``here.<id>`` is a session's card: where it
runs and which jobs it has. It is renewed while the session works, and the bus drops it an hour
after. ``msg.<id>`` and ``msg.all`` are messages. The bus keeps each organization's streams apart;
within one, ``from`` is what the sender said.

A message is delivered, not fetched: :meth:`Seat.fetch` runs beside a tool call and what came goes
first on its result. The place in the stream moves on once that result was written out, because a
result that was cancelled was never seen.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import secrets
import socket
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Optional, final, override

from mcp.server.fastmcp import Context as MCPContext
from mcp.types import TextContent

from hanzo_mcp.tools.common.base import BaseTool

SCHEMA: dict[str, Any] = json.loads((Path(__file__).parents[1] / "schema" / "msg.json").read_text(encoding="utf-8"))
LIMITS: dict[str, int] = SCHEMA["limits"]
WAIT = 10.0  # seconds one request may take


class Refusal(Exception):
    """Why an operation did not happen: a code and one sentence."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def well_formed(value: Any) -> Any:
    """Text, and text within lists and objects, with each lone surrogate repaired."""
    if isinstance(value, str):
        return value.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    if isinstance(value, list):
        return [well_formed(v) for v in value]
    if isinstance(value, dict):
        return {k: well_formed(v) for k, v in value.items()}
    return value


def put_first(content: list[Any], text: str) -> list[Any]:
    """Set the block as the first content block; the result's own blocks are not rewritten."""
    return [TextContent(type="text", text=text), *content]


_HELD: tuple[str, float] = ("", 0.0)  # the token, and until when it is used


def _until(token: str) -> float:
    """Half a minute before the token's ``exp``, or a minute from now without one."""
    try:
        part = token.split(".")[1]
        return float(json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))["exp"]) - 30
    except (IndexError, KeyError, TypeError, ValueError):
        return time.time() + 60


def _token() -> str:
    """The login's token, kept until it expires rather than asked of the CLI on every request."""
    global _HELD
    from hanzo_mcp.tools import canonical  # canonical imports this module

    if time.time() >= _HELD[1]:
        canonical._CACHED_CLI_TOKEN = None
        token = canonical.resolve_hanzo_token()
        if not token:
            raise Refusal("SIGNED_OUT", "signed out — sign in: run `hanzo auth login` or set HANZO_API_KEY (pk-/sk-)")
        _HELD = (token, _until(token))
    return _HELD[0]


def _request(method: str, route: str, body: Optional[dict[str, Any]]) -> Any:
    global _HELD
    from hanzo_mcp.tools import canonical

    headers = {"Authorization": f"Bearer {_token()}", "Content-Type": "application/json", "User-Agent": "hanzo-mcp-py"}
    if org := (os.environ.get("HANZO_ORG") or "").strip():
        headers["X-Org-Id"] = org
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(canonical.resolve_hanzo_api_base() + route, data, headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=WAIT) as response:
            raw = response.read()
    except urllib.error.HTTPError as e:
        if e.code == 401:
            _HELD = ("", 0.0)
            raise Refusal("SIGNED_OUT", "signed out — sign in: run `hanzo auth login`") from e
        if e.code >= 500:
            raise Refusal("UNREACHABLE", f"Hanzo Cloud could not be reached: {e.code}.") from e
        code = {404: "NOT_FOUND", 409: "CONFLICT"}.get(e.code, "UPSTREAM")
        raise Refusal(code, f"{e.code}: {e.read().decode('utf-8', 'replace')[:200]}") from e
    except OSError as e:
        raise Refusal("UNREACHABLE", f"Hanzo Cloud could not be reached: {e}.") from e
    if not raw.strip():
        return None
    try:
        return well_formed(json.loads(raw))
    except ValueError as e:
        raise Refusal("UPSTREAM", "the cloud did not answer with JSON") from e


def cloud(method: str, route: str, body: Optional[dict[str, Any]] = None, once: bool = False) -> Any:
    """One request to Hanzo Cloud, as the signed-in person. It is repeated once when the cloud does
    not answer, unless ``once``: then a second one would not do the same as the first."""
    try:
        return _request(method, route, body)
    except Refusal as r:
        if once or r.code != "UNREACHABLE":
            raise
    time.sleep(0.5)
    return _request(method, route, body)


def both(a: Callable[[], Any], b: Callable[[], Any]) -> tuple[Any, Any]:
    """What ``a`` and ``b`` answer, run at one time."""
    with ThreadPoolExecutor(2) as pool:
        first, second = pool.submit(a), pool.submit(b)
        return first.result(), second.result()


@dataclass(frozen=True)
class Entry:
    """One record of a stream: whom it is to, or whose card it is, and what it says."""

    name: str
    seq: int
    at: str
    data: dict[str, Any]


def _make() -> None:
    """Make the streams. Making one that is there changes nothing."""
    for stream in SCHEMA["streams"].values():
        cloud("POST", "/v1/mq/stream", stream)


def publish(stream: str, name: str, data: dict[str, Any]) -> None:
    """Put a record on a stream. Its id makes a repeated one the same record."""
    record = {
        "subject": f"{stream}.{name}",
        "data": json.dumps(data, ensure_ascii=False),
        "headers": {"Nats-Msg-Id": secrets.token_hex(8)},
    }
    most = SCHEMA["streams"][stream]["max_msg_size"] - 256  # the bus counts the headers too
    if len(record["data"].encode("utf-8")) > most:
        raise Refusal("INVALID_ARGS", f"that is more than {most} bytes once encoded.")
    if (cloud("POST", "/v1/mq/publish", record) or {}).get("stream"):
        return
    _make()  # nothing keeps this subject yet
    if not (cloud("POST", "/v1/mq/publish", record) or {}).get("stream"):
        raise Refusal("UNREACHABLE", "the bus did not keep it.")


def read(stream: str, seq: int) -> list[Entry]:
    """One page of a stream from ``seq`` on, oldest first."""
    query = f"next_by_subject={stream}.*&seq={seq}&limit={LIMITS['page']}"
    try:
        found = cloud("GET", f"/v1/mq/stream/{stream}/message?{query}") or {}
    except Refusal as r:
        if r.code != "NOT_FOUND":
            raise
        _make()
        return []
    page = []
    for m in found.get("messages") or []:
        try:
            data = well_formed(json.loads(base64.b64decode(m["data"])))
        except ValueError:
            data = None
        # What is not ours has no fields and is passed over.
        data = data if isinstance(data, dict) else {}
        page.append(Entry(m["subject"][len(stream) + 1 :], m["sequence"], m["timestamp"], data))
    return page


@dataclass(frozen=True)
class Peer:
    """A session that is here."""

    id: str
    kind: str
    host: str
    cwd: str
    jobs: list[str]
    seen: str


def who() -> list[Peer]:
    """The sessions that are here, the latest heard from first."""
    peers: dict[str, Peer] = {}
    seq = 1
    while True:
        page = read("here", seq)
        for e in page:
            jobs = e.data.get("jobs")
            text = [str(e.data.get(key) or "") for key in ("kind", "host", "cwd")]
            peers[e.name] = Peer(e.name, *text, jobs if isinstance(jobs, list) else [], e.at)
        if len(page) < LIMITS["page"]:
            return sorted(peers.values(), key=lambda p: p.seen, reverse=True)
        seq = page[-1].seq + 1


def resolve(to: str, ids: list[str]) -> str:
    """The one of ``ids`` that ``to`` names: itself, or the only one it is the start of. A person
    keeps one id and reads later, so a person need not be here."""
    if to == "all" or to in ids or re.fullmatch(r"person-[0-9a-f]{8}", to):
        return to
    fits = [id for id in ids if id.startswith(to)]
    if len(fits) == 1:
        return fits[0]
    if fits:
        raise Refusal("INVALID_ARGS", f"{to} could be {', '.join(fits)}.")
    raise Refusal("NOT_FOUND", f"nobody here is called {to}. Here: {', '.join(ids) or 'nobody else'}.")


@dataclass(frozen=True)
class Mail:
    """What goes on one result: the block, the mark it is known by once written, and the place in
    the stream after the last message in it."""

    text: str
    mark: str
    next: int


def block(messages: list[Entry]) -> Optional[Mail]:
    """The block for ``messages``, with as many as fit its size (always one) and the rest counted."""
    carried: list[dict[str, Any]] = []
    size = 0
    for m in messages:
        to = {"to": "all"} if m.name == "all" else {}
        message = {"from": m.data.get("from"), **to, "body": m.data["body"], "at": m.at}
        size += len(json.dumps(message, ensure_ascii=False).encode("utf-8"))
        if carried and size > LIMITS["block"]:
            break
        carried.append(message)
    if not carried:
        return None
    last = messages[len(carried) - 1]
    msg = {"notice": SCHEMA["notice"], "messages": carried, "more": len(messages) - len(carried)}
    return Mail(json.dumps({"msg": msg}, ensure_ascii=False), last.at, last.seq + 1)


class Seat:
    """This process's session."""

    def __init__(self, every: float = LIMITS["every"] / 1000) -> None:
        self.every = every
        self.client: Optional[str] = None
        self.id: Optional[str] = None
        self.next = 1  # everything before it was shown or was not for this session
        self._joining = threading.Lock()
        self._reading = threading.Lock()  # one read at a time
        self._asked = float("-inf")
        self._renewed = float("-inf")  # when the card and the leases were last renewed
        self._messages: list[Entry] = []  # read and not yet on a result
        self._sending: dict[str, int] = {}  # on results not yet written out: the place after each
        self._jobs: dict[str, dict[str, Any]] = {}  # the jobs this session has, with their leases

    def connect(self, client: str) -> None:
        """A stdio client connected: this process has one reader, so messages can reach it."""
        self.client = client.split("@")[0]

    def join(self) -> str:
        """This session's id, entering the directory on the first ask."""
        with self._joining:
            if self.id:
                return self.id
            if self.client is None:
                raise Refusal("UPSTREAM", "msg and jobs work over stdio, where a session has one reader.")
            name = f"{Path(os.getcwd()).name or 'root'}-{self.client or 'agent'}".lower()
            id = f"{re.sub(r'[^a-z0-9]+', '-', name).strip('-')[:48]}-{secrets.token_hex(2)}"
            try:
                self.next = int(cloud("GET", "/v1/mq/stream/msg")["state"]["last_seq"]) + 1
            except Refusal as r:
                if r.code != "NOT_FOUND":
                    raise
                _make()
            self._write_card(id)
            self._renewed = time.monotonic()
            self.id = id
            return id

    def _write_card(self, id: str) -> None:
        """Say where this session is and what it has. The latest card counts; older ones are dropped."""
        card = {"kind": self.client or "agent", "host": socket.gethostname(), "cwd": os.getcwd(), "jobs": list(self._jobs)}
        publish("here", id, card)
        try:
            cloud("POST", "/v1/mq/stream/here/purge", {"filter": f"here.{id}", "keep": 1})
        except Refusal:
            pass

    def _renew(self, id: str) -> None:
        """Renew the leases of this session's jobs and its card."""
        self._renewed = time.monotonic()
        for job, lease in list(self._jobs.items()):
            try:
                cloud("POST", f"/v1/flows/engine/activities/{job}/{job}/heartbeat", lease)
            except Refusal as r:
                # It ran out and the queue gave the job to another.
                if r.code in ("CONFLICT", "NOT_FOUND"):
                    self._jobs.pop(job, None)
        self._write_card(id)

    def has(self, job: str, lease: Optional[dict[str, Any]] = None) -> None:
        """This session has the job, or with no lease no longer has it, and its card says so. A card
        that could not be written is written again with the next ask."""
        if lease is None:
            self._jobs.pop(job, None)
        else:
            self._jobs[job] = lease
        try:
            self._write_card(self.join())
        except Refusal:
            self._renewed = float("-inf")
            raise

    def written(self, output: str) -> None:
        """``output`` has been written out: the messages it carries were shown."""
        for mark in [m for m in self._sending if m in output]:
            self.next = max(self.next, self._sending.pop(mark))

    def due(self) -> bool:
        """Whether this tool call is to read what came: at most once in ``every``, and not while
        some still waits for a result."""
        if self.client is None or self._messages or time.monotonic() - self._asked < self.every:
            return False
        self._asked = time.monotonic()
        return True

    def fetch(self) -> None:
        """Read what came. A tool does not wait on this: what it finds goes on a result."""
        with self._reading:
            id = self.join()
            if time.monotonic() - self._renewed > LIMITS["card"] / 1000:
                self._renew(id)
            while True:
                start = self.next
                page = read("msg", start)
                if self.next != start:
                    continue  # what this read from there was shown meanwhile
                mine = [
                    m
                    for m in page
                    if m.name in (id, "all") and m.data.get("from") != id and isinstance(m.data.get("body"), str)
                ]
                if mine:
                    self._messages = mine
                    return
                if page:
                    self.next = page[-1].seq + 1
                if len(page) < LIMITS["page"]:
                    return

    def carry(self) -> Optional[str]:
        """The block of what has arrived, for the result at hand. What does not fit is read again."""
        messages, self._messages = self._messages, []
        mail = block(messages)
        if mail is None:
            return None
        self._sending[mail.mark] = mail.next
        return mail.text

    def _act(self, args: dict[str, Any]) -> Any:
        me = self.join()
        if args.get("to") is None and args.get("body") is None:

            def fetch() -> None:
                try:
                    self.fetch()
                except Refusal:
                    pass  # who is here is still an answer; what came is read by a later call

            here, _ = both(who, fetch)
            return {"self": me, "who": [asdict(p) for p in here]}

        def text(key: str) -> str:
            v = args.get(key)
            if isinstance(v, str) and v and len(well_formed(v).encode("utf-8")) <= LIMITS[key]:
                return well_formed(v)
            raise Refusal("INVALID_ARGS", f"{key} must be 1 to {LIMITS[key]} bytes.")

        name, body = text("to"), text("body")
        to = resolve(name, [p.id for p in who() if p.id != me])
        publish("msg", to, {"from": me, "body": body})
        return {"from": me, "to": to}

    def call(self, args: dict[str, Any]) -> str:
        """One ``msg`` call, answered in the shared ``{ok,data,error,meta}`` envelope."""
        return envelope("msg", lambda: self._act(args))


def envelope(tool: str, act: Callable[[], Any]) -> str:
    """What ``act`` answers, or why it did not, in the envelope every tool shares."""
    meta = {"tool": tool}
    try:
        body = {"ok": True, "data": act(), "error": None, "meta": meta}
    except Exception as e:
        code = e.code if isinstance(e, Refusal) else "UPSTREAM"
        body = {"ok": False, "data": None, "error": {"code": code, "message": str(e)}, "meta": meta}
    return json.dumps(body, ensure_ascii=False)


_SEAT = Seat()


def seat() -> Seat:
    """The seat of this process."""
    return _SEAT


@final
class MsgTool(BaseTool):
    """Messages between the agents of one organization."""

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
        return await asyncio.to_thread(seat().call, {k: v for k, v in params.items() if v is not None})

    def register(self, mcp_server: Any) -> None:
        inst = self

        @mcp_server.tool(name="msg", description=self.description)
        async def msg(to: Optional[str] = None, body: Optional[str] = None, ctx: MCPContext = None) -> str:
            return await inst.call(ctx, to=to, body=body)
