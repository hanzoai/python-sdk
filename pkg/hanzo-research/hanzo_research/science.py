"""Hanzo Science runs on `/v1/science`: every build, test, benchmark, eval, training and model run.

    r = Research()
    run = r.science.runs.create(dispatch=True, kind="test", target="dgx", command="make test")
    r.science.runs.wait(run["run_id"])
    r.science.machines.list()

Cloud resolves `target` (a device id or a machine name), picks the queue, deduplicates on
`idempotency_key` and says why a queued run waits. A build or a test needs no study; a bench,
eval or train names a `study_id` and a `benchmark_id` and is pre-registered before it is queued.
"""

from __future__ import annotations

import json
import socket
import time
from typing import TYPE_CHECKING, Any, Mapping
import urllib.error
from urllib.parse import quote

from . import wire
from .errors import Denied, Error

if TYPE_CHECKING:
    from .client import Research

__all__ = ["RUNS_PATH", "MACHINES_PATH", "EVENTS_PATH", "ENDED", "Science", "Runs", "Machines"]

RUNS_PATH = "/v1/science/runs"
MACHINES_PATH = "/v1/science/machines"
EVENTS_PATH = "/v1/flow/events"

#: The states a run does not leave.
ENDED = ("completed", "failed", "canceled")

_TERMINAL_EVENTS = ("activity.completed", "activity.failed", "activity.canceled", "activity.timedout")


def _run(run_id: str) -> str:
    if not run_id.strip():
        raise ValueError("run_id is required")
    return f"{RUNS_PATH}/{quote(run_id.strip(), safe='')}"


def _refresh_token(client: Research) -> bool:
    """Re-fetch the credential when a long wait outlives it."""
    try:
        import hanzo_login as _login

        _login.forget()
    except Exception:
        pass
    try:
        fresh = wire.token()
    except Exception:
        return False
    if not fresh or fresh == getattr(client.http, "_token", None):
        return False
    client.http._token = fresh
    client.http._checked = False
    return True


def _await_event(stream: Any, job_id: str) -> None:
    """Read server-sent events until one ends `job_id`, or the stream closes."""
    for raw in iter(stream.readline, b""):
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        if not line.startswith("data:"):
            continue
        try:
            event = json.loads(line[5:])
        except ValueError:
            continue
        if not isinstance(event, Mapping) or event.get("kind") not in _TERMINAL_EVENTS:
            continue
        if job_id in (event.get("workflow_id"), event.get("activityId"), event.get("id")):
            return


class Runs:
    """`/v1/science/runs`."""

    def __init__(self, client: Research) -> None:
        self._client = client

    def create(self, **run: Any) -> dict[str, Any]:
        """Queue (`dispatch=True`) or record a run. Keywords are the request's fields."""
        return self._client.http.post(RUNS_PATH, {k: v for k, v in run.items() if v is not None})

    def list(
        self,
        *,
        study: str | None = None,
        benchmark: str | None = None,
        candidate: str | None = None,
        kind: str | None = None,
    ) -> dict[str, Any]:
        """The runs, with state, machine, who asked and why each one waits."""
        query = {"study": study, "benchmark": benchmark, "candidate": candidate, "kind": kind}
        return self._client.http.get(RUNS_PATH, {k: v for k, v in query.items() if v} or None)

    def get(self, run_id: str) -> dict[str, Any]:
        """One run: state, exit code, output tail and artifacts."""
        return self._client.http.get(_run(run_id))

    def cancel(self, run_id: str, *, reason: str = "") -> dict[str, Any]:
        """Cancel a queued or running run."""
        return self._client.http.post(f"{_run(run_id)}/cancel", {"reason": reason} if reason else {})

    def wait(self, run_id: str, *, timeout: float = 600.0, window: float = 15.0) -> dict[str, Any]:
        """The run once it has ended, woken by the event stream.

        The run is read before each stream is opened, and each read of the stream is bounded by
        `window` seconds, so an event missed between the two is found by the next read.
        """
        deadline = time.monotonic() + timeout
        refreshed = False
        while True:
            try:
                run = self.get(run_id)
                state = str(run.get("state") or "")
                if state in ENDED:
                    return run
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    why = f", waiting: {run['waiting']}" if run.get("waiting") else ""
                    raise Error(f"timed out waiting for run {run_id!r} (state {state!r}{why})")
                stream = self._client.http.open_stream(EVENTS_PATH, timeout=min(window, remaining))
                try:
                    _await_event(stream, str(run.get("job_id") or ""))
                finally:
                    stream.close()
                refreshed = False
            except (Denied, urllib.error.HTTPError) as err:
                status = getattr(err, "status", getattr(err, "code", 0))
                if refreshed or status not in (0, 401, 403) or not _refresh_token(self._client):
                    raise
                refreshed = True
                continue
            except (TimeoutError, socket.timeout):
                continue
            # A stream that closed early is reopened after a pause, never in a tight loop.
            time.sleep(min(1.0, max(0.0, deadline - time.monotonic())))


class Machines:
    """`/v1/science/machines`."""

    def __init__(self, client: Research) -> None:
        self._client = client

    def list(self) -> list[dict[str, Any]]:
        """Each computer once: device id, name, online, memory and the runs it executes."""
        return self._client.http.get(MACHINES_PATH)["machines"]


class Science:
    """`client.science.runs` and `client.science.machines`."""

    def __init__(self, client: Research) -> None:
        self.runs = Runs(client)
        self.machines = Machines(client)
