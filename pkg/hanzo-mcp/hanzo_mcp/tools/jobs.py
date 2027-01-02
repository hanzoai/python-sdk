"""``jobs``: the work the people and agents of one organization share, on Hanzo Cloud.

``schema/jobs.json`` is a copy of hanzoai/mcp's, which defines the tool, its limits and the
operations it calls; the Rust and TypeScript servers do the same. Who holds what is the server's
to decide: nothing is kept or queued here.
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Union, final, override

from mcp.server.fastmcp import Context as MCPContext

from hanzo_mcp.tools.common.base import BaseTool
from hanzo_mcp.tools.msg import Refusal, cloud, seat, well_formed

SCHEMA: dict[str, Any] = json.loads((Path(__file__).parents[1] / "schema" / "jobs.json").read_text(encoding="utf-8"))
LIMITS: dict[str, int] = SCHEMA["limits"]
ID = re.compile(SCHEMA["patterns"]["id"].strip("^$"))
ENDS = ("result", "failed", "back")


@dataclass(frozen=True)
class List:
    pass


@dataclass(frozen=True)
class Add:
    job: dict[str, Any]


@dataclass(frozen=True)
class Take:
    id: str


@dataclass(frozen=True)
class Done:
    id: str
    end: str
    text: str


Request = Union[List, Add, Take, Done]


def _refuse(why: str) -> Refusal:
    return Refusal("INVALID_ARGS", why)


def parse(args: dict[str, Any]) -> Request:
    """One request, parsed from the arguments. A call that is none of these cannot be made."""

    def given(key: str) -> bool:
        return args.get(key) is not None

    def text(key: str, most: int) -> str:
        v = args.get(key)
        if isinstance(v, str) and v and len(well_formed(v).encode("utf-8")) <= most:
            return well_formed(v)
        raise _refuse(f"{key} must be 1 to {most} bytes.")

    ends = [k for k in ENDS if given(k)]
    take = args.get("take") is True
    adds = any(given(k) for k in ("title", "goal", "touches", "to"))
    if given("id"):
        id = text("id", 64)
        if not ID.fullmatch(id):
            raise _refuse("that is not a job id.")
        if take and not ends and not adds:
            return Take(id)
        if not take and len(ends) == 1 and not adds:
            return Done(id, ends[0], text(ends[0], LIMITS["text"]))
        raise _refuse("with an id give exactly one of take, result, failed or back.")
    if take or ends:
        raise _refuse("take, result, failed and back need an id.")
    if not adds:
        return List()
    if not given("title"):
        raise _refuse("a new job needs a title.")
    job: dict[str, Any] = {"title": text("title", LIMITS["title"])}
    if given("goal"):
        job["goal"] = text("goal", LIMITS["text"])
    if given("to"):
        job["to"] = text("to", 128)
    if given("touches"):
        all_ = args["touches"]
        fits = lambda t: isinstance(t, str) and 0 < len(well_formed(t).encode("utf-8")) <= LIMITS["touch"]
        if not isinstance(all_, list) or len(all_) > LIMITS["touches"] or not all(map(fits, all_)):
            raise _refuse(f"touches is at most {LIMITS['touches']} short names.")
        job["touches"] = well_formed(all_)
    return Add(job)


def _act(request: Request) -> Any:
    match request:
        case List():
            return cloud("GET", "/v1/jobs")
        case Add(job=job):
            return cloud("POST", "/v1/jobs", job)
        case Take(id=id):
            return cloud("POST", f"/v1/jobs/{id}/take", {"session": seat().id})
        case Done(id=id, end=end, text=text):
            return cloud("POST", f"/v1/jobs/{id}/done", {"session": seat().id, end: text})


def answer(args: dict[str, Any]) -> str:
    """One ``jobs`` call, answered in the shared ``{ok,data,error,meta}`` envelope."""
    meta = {"tool": "jobs"}
    try:
        body = {"ok": True, "data": _act(parse(args)), "error": None, "meta": meta}
    except Refusal as r:
        body = {"ok": False, "data": None, "error": {"code": r.code, "message": r.message}, "meta": meta}
    except Exception as e:
        body = {"ok": False, "data": None, "error": {"code": "UPSTREAM", "message": str(e)}, "meta": meta}
    return json.dumps(body, ensure_ascii=False)


@final
class JobsTool(BaseTool):
    """The work the people and agents of one organization share."""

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
        return await asyncio.to_thread(answer, {k: v for k, v in params.items() if v is not None})

    def register(self, mcp_server: Any) -> None:
        inst = self

        @mcp_server.tool(name="jobs", description=self.description)
        async def jobs(
            title: Optional[str] = None,
            goal: Optional[str] = None,
            touches: Optional[list[str]] = None,
            to: Optional[str] = None,
            id: Optional[str] = None,
            take: Optional[bool] = None,
            result: Optional[str] = None,
            failed: Optional[str] = None,
            back: Optional[str] = None,
            ctx: MCPContext = None,
        ) -> str:
            return await inst.call(
                ctx, title=title, goal=goal, touches=touches, to=to, id=id, take=take,
                result=result, failed=failed, back=back,
            )
