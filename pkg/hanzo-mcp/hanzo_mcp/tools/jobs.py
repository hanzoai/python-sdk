"""``jobs``: the work the agents of one organization share, on Hanzo Cloud's task queue.

``schema/jobs.json`` is a copy of hanzoai/mcp's, which defines the tool and its limits; the Rust
and TypeScript servers do the same. A job is one task on a queue of its own name, so a claim is for
that job and the queue gives it to one. The lease is renewed while the session works. Nothing is
kept here.
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Union, final, override
from urllib.parse import quote

from mcp.server.fastmcp import Context as MCPContext

from hanzo_mcp.tools.common.base import BaseTool
from hanzo_mcp.tools.msg import Peer, Refusal, both, cloud, envelope, seat, well_formed, who

SCHEMA: dict[str, Any] = json.loads((Path(__file__).parents[1] / "schema" / "jobs.json").read_text(encoding="utf-8"))
LIMITS: dict[str, int] = SCHEMA["limits"]
QUEUE: str = SCHEMA["queue"]
ID = re.compile("[A-Za-z0-9][A-Za-z0-9_-]*")
ENDS = ("result", "failed", "back")
ENDED = {"COMPLETED": "done", "FAILED": "failed", "CANCELED": "canceled"}
ORDER = ("taken", "open", "failed", "done", "canceled")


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
class End:
    id: str
    how: str
    text: str


Request = Union[List, Add, Take, End]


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
    adds = any(given(k) for k in ("title", "goal", "touches"))
    if given("id"):
        id = text("id", 64)
        if not ID.fullmatch(id):
            raise _refuse("that is not a job id.")
        if take and not ends and not adds:
            return Take(id)
        if not take and len(ends) == 1 and not adds:
            return End(id, ends[0], text(ends[0], LIMITS["text"]))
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
    if given("touches"):
        all_ = args["touches"]
        fits = lambda t: isinstance(t, str) and 0 < len(well_formed(t).encode("utf-8")) <= LIMITS["touch"]
        if not isinstance(all_, list) or len(all_) > LIMITS["touches"] or not all(map(fits, all_)):
            raise _refuse(f"touches is at most {LIMITS['touches']} short names.")
        job["touches"] = well_formed(all_)
    return Add(job)


@dataclass(frozen=True)
class Job:
    """A job as the board shows it: ``state`` is open, taken, done, failed or canceled; ``source``
    added it, ``by`` has it or ended it, ``note`` is what came of it."""

    id: str
    state: str
    title: str
    goal: Optional[str]
    touches: list[str]
    source: Optional[str]
    by: Optional[str]
    at: Optional[str]
    note: Optional[str]

    def shown(self) -> dict[str, Any]:
        fields = {("from" if k == "source" else k): v for k, v in asdict(self).items()}
        return {k: v for k, v in fields.items() if v is not None}


def _time(value: Any) -> Optional[datetime]:
    try:
        # Python reads at most six digits of a second.
        return datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def view(task: dict[str, Any], peers: list[Peer], now: datetime) -> Job:
    """The job a task is. Its holder is the session whose card has it, else the person whose login
    took it. A lease that ran out holds nothing."""
    given = task.get("input") or {}
    result = task.get("result") if isinstance(task.get("result"), dict) else {}
    id = task["execution"]["workflowId"]
    status = str(task.get("status", "")).removeprefix("ACTIVITY_TASK_STATE_")
    lease = _time(task.get("leaseExpiry"))
    live = status == "STARTED" and lease is not None and lease > now
    state = ENDED.get(status) or ("taken" if live else "open")
    if state == "taken":
        by = next((p.id for p in peers if id in p.jobs), None) or task.get("identity")
    else:
        by = result.get("by")
    return Job(
        id=id,
        state=state,
        title=given.get("title") or "",
        goal=given.get("goal"),
        touches=list(given.get("touches") or []),
        source=given.get("from"),
        by=by,
        at=task.get("startTime"),
        note=result.get("text") or task.get("failureCause") or task.get("lastBusyReason"),
    )


def clash(job: Job, jobs: list[Job]) -> Optional[Job]:
    """The taken job that touches something ``job`` touches, if any."""
    return next((j for j in jobs if j.id != job.id and j.state == "taken" and set(j.touches) & set(job.touches)), None)


@dataclass(frozen=True)
class Board:
    tasks: dict[str, dict[str, Any]]
    jobs: list[Job]
    peers: list[Peer]

    def find(self, id: str) -> Job:
        for job in self.jobs:
            if job.id == id:
                return job
        raise Refusal("NOT_FOUND", f"there is no job {id}.")


def _tasks() -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    cursor = ""
    while True:
        page = cloud("GET", f"{QUEUE}?pageSize=1000&cursor={quote(cursor, safe='')}") or {}
        for task in page.get("activities") or []:
            if (task.get("type") or {}).get("name") == "job":
                found[task["execution"]["workflowId"]] = task
        cursor = page.get("nextCursor") or ""
        if not cursor:
            return found


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _board() -> Board:
    """Every job, as the queue and the directory have them now."""
    peers, tasks = both(who, _tasks)
    now = _now()
    return Board(tasks, [view(t, peers, now) for t in tasks.values()], peers)


def _lease(task: dict[str, Any]) -> dict[str, Any]:
    return {key: task.get(key) for key in ("identity", "leaseEpoch", "leaseToken")}


def _step(id: str, verb: str, body: dict[str, Any]) -> dict[str, Any]:
    return cloud("POST", f"{QUEUE}/{id}/{id}/{verb}", body, once=True)


def _list() -> dict[str, Any]:
    board, now = _board(), _now()

    def recent(job: Job) -> bool:
        ended = _time(board.tasks[job.id].get("closeTime"))
        kept = ended is not None and (now - ended).total_seconds() * 1000 < LIMITS["ended"]
        return job.state in ("open", "taken") or kept

    jobs = sorted(filter(recent, board.jobs), key=lambda j: (ORDER.index(j.state), j.at or ""))
    return {"jobs": [j.shown() for j in jobs]}


def _add(job: dict[str, Any]) -> dict[str, Any]:
    source = seat().join()
    id = f"job-{secrets.token_hex(4)}"
    task = {
        "activityId": id,
        "runId": id,
        "requestId": id,
        "activityType": {"name": "job"},
        "taskQueue": id,
        "heartbeatTimeout": f"{LIMITS['lease']}s",
        "input": {**job, "from": source},
    }
    return view(cloud("POST", QUEUE, task), [], _now()).shown()


def _take(id: str) -> dict[str, Any]:
    me = seat().join()
    before = _board()
    job = before.find(id)
    if job.state != "open":
        raise Refusal("CONFLICT", f"{job.by} has it." if job.state == "taken" else f"it is {job.state}.")

    def busy(other: Job) -> Refusal:
        same = ", ".join(t for t in other.touches if t in job.touches)
        return Refusal("CONFLICT", f"{other.by} has {other.id} ({other.title}), which touches {same}.")

    if other := clash(job, before.jobs):
        raise busy(other)
    claim = {"taskQueue": id, "identity": me, "leaseSeconds": LIMITS["lease"]}
    task = cloud("POST", f"{QUEUE}/claim", claim, once=True)
    if not task:
        raise Refusal("CONFLICT", "someone took it just now.")
    lease = _lease(task)
    try:
        seat().has(id, lease)
        # Two that touch the same thing may be taken at one moment. Each then sees the other here,
        # and gives its own back: never both, at worst neither.
        if other := clash(job, _board().jobs):
            raise busy(other)
    except Refusal as why:
        with suppress(Refusal):
            _step(id, "release", {**lease, "reason": why.message})
        with suppress(Refusal):
            seat().has(id)
        raise
    return replace(view(task, [], _now()), by=me).shown()


def _end(id: str, how: str, text: str) -> dict[str, Any]:
    me = seat().join()
    board = _board()
    job = board.find(id)
    if job.state != "taken":
        raise Refusal("CONFLICT", f"nobody has it; it is {job.state}.")
    if job.by != me and any(p.id == job.by for p in board.peers):
        raise Refusal("CONFLICT", f"{job.by} has it.")
    lease = _lease(board.tasks[id])
    if how == "result":
        task = _step(id, "complete", {**lease, "result": {"text": text, "by": me}})
    elif how == "failed":
        task = _step(id, "fail", {**lease, "cause": text})
    else:
        task = _step(id, "release", {**lease, "reason": text})
    with suppress(Refusal):
        seat().has(id)
    return view(task, [], _now()).shown()


def _act(request: Request) -> Any:
    match request:
        case List():
            return _list()
        case Add(job=job):
            return _add(job)
        case Take(id=id):
            return _take(id)
        case End(id=id, how=how, text=text):
            return _end(id, how, text)


def answer(args: dict[str, Any]) -> str:
    """One ``jobs`` call, answered in the shared ``{ok,data,error,meta}`` envelope."""
    return envelope("jobs", lambda: _act(parse(args)))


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
            id: Optional[str] = None,
            take: Optional[bool] = None,
            result: Optional[str] = None,
            failed: Optional[str] = None,
            back: Optional[str] = None,
            ctx: MCPContext = None,
        ) -> str:
            return await inst.call(
                ctx, title=title, goal=goal, touches=touches, id=id, take=take,
                result=result, failed=failed, back=back,
            )
