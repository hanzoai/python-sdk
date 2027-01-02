"""``msg``: messages between the agents of one organization, through Hanzo Cloud.

``schema/msg.json`` is a copy of hanzoai/mcp's, which defines the tool, its limits and the four
operations it calls; the Rust and TypeScript servers do the same. The server knows who sends
from the login, gives each session its id and drops the ones that are gone. Locally there is
only an outbox, for a message the cloud could not be reached for.

A message is delivered, not fetched: :meth:`Seat.take` runs beside a tool call and what came
goes first on its result. It is acknowledged when a later call arrives, because a result that
was cancelled or cut off was never seen.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional, final, override

from mcp.server.fastmcp import Context as MCPContext
from mcp.types import TextContent

from hanzo_mcp.tools.common.base import BaseTool

SCHEMA: dict[str, Any] = json.loads((Path(__file__).parents[1] / "schema" / "msg.json").read_text(encoding="utf-8"))
LIMITS: dict[str, int] = SCHEMA["limits"]
WAIT = 10.0  # seconds one request may take
STDIO = "msg works over stdio, where a mailbox has one reader."


class Refusal(Exception):
    """Why an operation did not happen. ``UNREACHABLE`` is what a message waits out in the outbox."""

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


def block(messages: list[Any], more: int, failed: Optional[list[Any]] = None) -> Optional[tuple[str, list[str]]]:
    """The block for ``messages``, with as many as fit its size (always one), the rest counted, and
    for ``failed``, the queued messages the cloud refused."""
    carried: list[Any] = []
    size = 0
    for message in messages:
        size += len(json.dumps(message, ensure_ascii=False).encode("utf-8"))
        if carried and size > LIMITS["block"]:
            break
        carried.append(message)
    if not carried and not failed:
        return None
    ids = [m["messageId"] for m in carried if isinstance(m, dict) and isinstance(m.get("messageId"), str)]
    body = {"notice": SCHEMA["notice"], "messages": carried, "more": more + len(messages) - len(carried)}
    if failed:
        body["failed"] = failed
    return json.dumps({"msg": body}, ensure_ascii=False), ids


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


def cloud(method: str, route: str, body: Optional[dict[str, Any]] = None) -> Any:
    """One request to Hanzo Cloud, as the signed-in person."""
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
        raise Refusal("UPSTREAM", f"{e.code}: {e.read().decode('utf-8', 'replace')[:200]}") from e
    except OSError as e:
        raise Refusal("UNREACHABLE", f"Hanzo Cloud could not be reached: {e}.") from e
    try:
        return well_formed(json.loads(raw))
    except ValueError as e:
        raise Refusal("UPSTREAM", "the cloud did not answer with JSON") from e


class Seat:
    """This process's session."""

    def __init__(self, root: Path, every: float = LIMITS["every"] / 1000) -> None:
        self.root = root
        self.every = every
        self.client: Optional[str] = None
        self.id: Optional[str] = None
        self._shown: set[str] = set()  # written out; acknowledged when the next call arrives
        self._sending: set[str] = set()  # on results not yet written out
        self._asked = float("-inf")
        self._asking = False
        self._messages: list[Any] = []  # fetched and not yet on a result
        self._more = 0
        self._failed: list[Any] = []

    @property
    def outbox(self) -> Path:
        """The outbox of this session's name, so that a restart finds what it queued."""
        name = f"{Path(os.getcwd()).name}-{self.client or ''}".lower()
        return self.root / re.sub(r"[^a-z0-9]", "-", name)[:64]

    def connect(self, client: str) -> None:
        """A stdio client connected: this process has one reader, so it may have a mailbox."""
        self.client = client.split("@")[0]

    def join(self) -> str:
        """This session's id, entering the directory on the first ask."""
        if self.id:
            return self.id
        if self.client is None:
            raise Refusal("UPSTREAM", STDIO)
        cwd = os.getcwd()
        kind = self.client or "agent"
        body = {"name": f"{Path(cwd).name or 'root'}-{kind}", "kind": kind, "cwd": cwd}
        answer = cloud("POST", "/v1/msg/join", body)
        if not isinstance(answer, dict) or not isinstance(answer.get("id"), str):
            raise Refusal("UPSTREAM", "the cloud gave this session no id.")
        self.id = answer["id"]
        return self.id

    def written(self, output: str) -> None:
        """``output`` has been written out: the messages it carries were shown."""
        for id in [i for i in self._sending if i in output]:
            self._sending.discard(id)
            self._shown.add(id)

    def _queued(self) -> list[Path]:
        """The messages waiting to be sent, oldest first."""
        try:
            return sorted(p for p in self.outbox.iterdir() if p.suffix == ".json" and not p.name.startswith("."))
        except OSError:
            return []

    def _keep(self, id: str, record: dict[str, Any]) -> None:
        self.outbox.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.outbox.chmod(0o700)
        tmp = self.outbox / f".{id}"
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(record, f)
        os.replace(tmp, self.outbox / f"{id}.json")

    def _flush(self, session: str) -> None:
        """Send what waits in the outbox, oldest first, until the cloud is away."""
        for path in self._queued():
            try:
                record = json.loads(path.read_bytes())
            except (OSError, ValueError):
                continue
            try:
                cloud("POST", "/v1/msg/send", {**record, "session": session})
            except Refusal as r:
                if r.code != "UPSTREAM":
                    raise
                self._failed.append({"messageId": record.get("messageId"), "to": record.get("to"), "error": r.message})
            path.unlink(missing_ok=True)

    def due(self) -> Optional[list[str]]:
        """Whether this tool call is to ask for messages, and with what to acknowledge: at most
        once in ``every``, one ask at a time, and none while some still wait for a result."""
        recently = time.monotonic() - self._asked < self.every
        if self.client is None or self._asking or self._messages or recently:
            return None
        self._asking, self._asked = True, time.monotonic()
        ids, self._shown = sorted(self._shown), set()
        return ids

    def fetch(self, ack: list[str]) -> None:
        """Ask, as :meth:`due` allowed. Nothing waits on this: what it finds goes on a result."""
        try:
            session = self.join()
            self._flush(session)
            answer = cloud("POST", "/v1/msg/take", {"session": session, "ack": ack, "bytes": LIMITS["block"]})
            self._more = int(answer.get("more") or 0)
            self._messages = list(answer.get("messages") or [])
        except Exception:
            self._shown.update(ack)
        finally:
            self._asking = False

    def carry(self) -> Optional[tuple[str, list[str]]]:
        """What has arrived, for the result at hand. What does not fit is given again by the cloud."""
        messages, self._messages = self._messages, []
        more, self._more = self._more, 0
        failed, self._failed = self._failed, []
        mail = block(messages, more, failed)
        if mail:
            self._sending.update(mail[1])
        return mail

    def _act(self, args: dict[str, Any]) -> Any:
        if self.client is None:
            raise Refusal("UPSTREAM", STDIO)
        if args.get("to") is None and args.get("body") is None:
            me = self.join()
            return {**cloud("GET", "/v1/msg/who"), "self": me}

        def text(key: str) -> str:
            v = args.get(key)
            if isinstance(v, str) and v and len(well_formed(v).encode("utf-8")) <= LIMITS[key]:
                return well_formed(v)
            raise Refusal("INVALID_ARGS", f"{key} must be 1 to {LIMITS[key]} bytes.")

        to = text("to")
        record = {"messageId": f"{time.time_ns() // 1_000_000:013d}-{secrets.token_hex(8)}", "to": to, "body": text("body")}
        try:
            session = self.join()
            self._flush(session)
            return cloud("POST", "/v1/msg/send", {**record, "session": session})
        except Refusal as r:
            if r.code != "UNREACHABLE":
                raise
            if len(self._queued()) >= LIMITS["outbox"]:
                raise Refusal("UNREACHABLE", f"{r.message} The outbox is full.") from r
            self._keep(record["messageId"], record)
            return {"messageId": record["messageId"], "to": to, "queued": True}

    def call(self, args: dict[str, Any]) -> str:
        """One ``msg`` call, answered in the shared ``{ok,data,error,meta}`` envelope."""
        meta = {"tool": "msg"}
        try:
            body = {"ok": True, "data": self._act(args), "error": None, "meta": meta}
        except Refusal as r:
            body = {"ok": False, "data": None, "error": {"code": r.code, "message": r.message}, "meta": meta}
        except Exception as e:
            body = {"ok": False, "data": None, "error": {"code": "UPSTREAM", "message": str(e)}, "meta": meta}
        return json.dumps(body, ensure_ascii=False)


_SEAT: Optional[Seat] = None


def seat() -> Seat:
    """The seat of this process, its outbox under ``~/.hanzo/msg``."""
    global _SEAT
    if _SEAT is None:
        _SEAT = Seat(Path.home() / ".hanzo" / "msg" / "outbox")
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
