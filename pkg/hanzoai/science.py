"""Hanzo Science: every build, test, benchmark, eval, training and model run.

    run = c.science.runs.create(dispatch=True, kind="test", target="dgx", command="make test")
    c.science.runs.get(run["run_id"])
    c.science.runs.cancel(run["run_id"])
    c.science.machines.list()

Cloud resolves `target` (a device id or a machine name) and picks the queue.
A build or a test needs no study; a bench, eval or train names a `study_id` and
a `benchmark_id` and is pre-registered before it is queued.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Optional
from urllib.parse import quote

if TYPE_CHECKING:
    from hanzoai.client import Client

__all__ = ["Science", "Runs", "Machines"]

RUNS = "/v1/science/runs"
MACHINES = "/v1/science/machines"


def _run(run_id: str) -> str:
    if not run_id.strip():
        raise ValueError("run_id must be non-empty")
    return RUNS + "/" + quote(run_id.strip(), safe="")


class Runs:
    """`/v1/science/runs`."""

    def __init__(self, client: "Client") -> None:
        self._client = client

    def create(self, **run: Any) -> Dict[str, Any]:
        """Queue (`dispatch=True`) or record a run. Keywords are the request's fields."""
        return self._client.read("POST", RUNS, body=run)

    def list(
        self,
        *,
        study: Optional[str] = None,
        benchmark: Optional[str] = None,
        candidate: Optional[str] = None,
        kind: Optional[str] = None,
    ) -> Dict[str, Any]:
        """The runs, with state, machine, who asked and why each one waits."""
        return self._client.read(
            "GET", RUNS, query={"study": study, "benchmark": benchmark, "candidate": candidate, "kind": kind}
        )

    def get(self, run_id: str) -> Dict[str, Any]:
        """One run: state, exit code, output tail and artifacts."""
        return self._client.read("GET", _run(run_id))

    def cancel(self, run_id: str, *, reason: Optional[str] = None) -> Dict[str, Any]:
        """Cancel a queued or running run."""
        return self._client.read("POST", _run(run_id) + "/cancel", body={"reason": reason})


class Machines:
    """`/v1/science/machines`."""

    def __init__(self, client: "Client") -> None:
        self._client = client

    def list(self) -> List[Dict[str, Any]]:
        """Each computer once: device id, name, online, memory and the runs it executes."""
        return self._client.read("GET", MACHINES)["machines"]


class Science:
    """`client.science.runs` and `client.science.machines`."""

    def __init__(self, client: "Client") -> None:
        self.runs = Runs(client)
        self.machines = Machines(client)
