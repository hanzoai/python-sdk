"""`eval`: the cloud scores, no client does. Two routes, `POST /v1/eval/runs` and `GET /v1/eval/runs/{id}`.

    from hanzo_research import eval

    run = eval.run("gpqa-diamond", "zen7", arms=["claude-sonnet"], n=100)
    print(run.status, run.arms[0].accuracy, run.pair and run.pair.p)

A scored run has one producer, the eval service. It picks the items from its own registry,
sends them to a worker, grades the completions with a grader pinned at a commit, and files the
run and its receipt in the ledger on its own clock. This module can name a benchmark, a model,
the arms to pair it with, HOW MANY items, and the study, candidate and hypothesis the result is
for. It cannot send an item, a prompt, an expected answer, a completion, a score, or a time:
there is no parameter that takes one.

The caller's own IAM credential acts, billed to the caller's org, exactly as `Research` does.
A read never carries an item, a prompt, an expected answer or a completion either: only the
counts, the interval and the served digest the server derived.
"""

from __future__ import annotations

import re
import time
from typing import Any, Sequence
from dataclasses import field, dataclass

from .wire import Wire
from .errors import Error, Invalid
from .transport import Transport

__all__ = ["Eval", "EvalRun", "Arm", "Pair", "run", "get", "wait", "TERMINAL"]

# A run no longer moves once it says one of these.
TERMINAL = ("done", "partial", "failed")

_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_STUDY = re.compile(r"^[a-z0-9][a-z0-9-]{2,62}$")
_KEY = re.compile(r"^[\x21-\x7e]{1,200}$")


@dataclass
class Arm(Wire):
    """One model's side of a run: who served it, how many items it answered and how many it got right."""

    name: str = ""  # a is the model asked for, then b, c, d
    model: str = ""  # the catalog name asked for
    kind: str = ""  # engine | provider
    served: str = ""  # SHA-256 over the canonical JSON of the identity that answered, verified by the cloud
    answered: int | None = None  # items answered and accepted
    correct: int | None = None  # items the pinned grader marked right
    accuracy: float | None = None  # absent until the arm is graded
    lo: float | None = None  # Wilson 95% interval
    hi: float | None = None
    run: str = ""  # the ledger's id for the arm's run
    receipt: str = ""  # sha256:<hex> of the arm's run receipt


@dataclass
class Pair(Wire):
    """Arms a and b over the same items: the four cells, the exact McNemar p and the paired delta (b minus a)."""

    a_only: int = 0
    b_only: int = 0
    both: int = 0
    neither: int = 0
    p: float = 1.0
    delta: float = 0.0
    lo: float = 0.0
    hi: float = 0.0


@dataclass
class EvalRun(Wire):
    """One eval run as the service answers it."""

    id: str = ""
    status: str = ""  # queued | running | done | partial | failed
    benchmark: str = ""
    items: int = 0  # how many items the run drew
    created: str = ""  # the server's clock
    updated: str = ""
    arms: list[Arm] = field(default_factory=list)
    pair: Pair | None = None  # once arms a and b are graded
    reason: str = ""  # why a run failed

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL


class Eval:
    """The eval service on one credential and org (`Research().eval`, or the module functions)."""

    def __init__(self, transport: Transport):
        self.http = transport

    def run(
        self,
        benchmark: str,
        model: str,
        arms: Sequence[str] | None = None,
        n: int | None = None,
        candidate: str | None = None,
        hypothesis: str | None = None,
        study: str | None = None,
        key: str | None = None,
        wait: bool = True,
        poll: float = 2.0,
        timeout: float | None = None,
    ) -> EvalRun:
        """Start a run of `benchmark` on `model`, paired with each of `arms`, and wait for it.

        `model` is arm a, the matched baseline; the first of `arms` is the contrast, arm b; the rest
        are reported beside them. `n` is how many items; which ones is the server's. `candidate` and
        `hypothesis` are the `sha256:<hex>` ids of records the ledger already holds and `study` is a
        lineage's slug, never a claim. `key` makes the start idempotent: the same key answers the run
        it started. With `wait=False` the answer is the acknowledgement (id and status); otherwise
        this polls every `poll` seconds until the run is done, partial or failed, and gives up only
        if `timeout` is set.
        """
        if key is not None and (not isinstance(key, str) or not _KEY.match(key)):
            raise Invalid("key is 1 to 200 printable characters")
        ask = body(benchmark, model, arms, n, candidate, hypothesis, study)
        ack = self.http.post("/v1/eval/runs", ask, extra_headers={"Idempotency-Key": key} if key else None)
        if not isinstance(ack, dict) or not ack.get("id"):
            raise Error("the eval service answered no run id", 0, "POST", "/v1/eval/runs", ack)
        if not wait:
            return EvalRun(id=str(ack["id"]), status=str(ack.get("status") or "queued"))
        return self.wait(str(ack["id"]), poll=poll, timeout=timeout)

    def get(self, id: str) -> EvalRun:
        """One run, as the service reads it now. Another org's id is `Missing`."""
        if not isinstance(id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", id):
            raise Invalid(f"{id!r} is not a run id")
        return EvalRun.load(self.http.get(f"/v1/eval/runs/{id}"))

    def wait(self, id: str, poll: float = 2.0, timeout: float | None = None) -> EvalRun:
        """Poll a run until it is done, partial or failed."""
        end = None if timeout is None else time.monotonic() + timeout
        while True:
            got = self.get(id)
            if got.terminal:
                return got
            if end is not None and time.monotonic() >= end:
                raise Error(f"run {id} is still {got.status} after {timeout}s", 0, "GET", f"/v1/eval/runs/{id}")
            time.sleep(poll)


def body(
    benchmark: str,
    model: str,
    arms: Sequence[str] | None = None,
    n: int | None = None,
    candidate: str | None = None,
    hypothesis: str | None = None,
    study: str | None = None,
) -> dict[str, Any]:
    """The request body of a run: only what this module may say, checked before it is sent."""
    for name, v in (("benchmark", benchmark), ("model", model)):
        if not isinstance(v, str) or not v.strip():
            raise Invalid(f"{name} is a non-empty string")
    out: dict[str, Any] = {"benchmark": benchmark.strip(), "model": model.strip()}
    if arms:
        if isinstance(arms, str) or not all(isinstance(a, str) and a.strip() for a in arms):
            raise Invalid("an arm is a model name")
        out["arms"] = [a.strip() for a in arms]
    if n is not None:
        if isinstance(n, bool) or not isinstance(n, int) or n < 1:
            raise Invalid("n is how many items: a positive integer")
        out["n"] = n
    for name, v in (("candidate", candidate), ("hypothesis", hypothesis)):
        if v is not None:
            if not isinstance(v, str) or not _DIGEST.match(v):
                raise Invalid(f"{name} is the sha256:<64 hex> id of a record the ledger holds")
            out[name] = v
    if study is not None:
        if not isinstance(study, str) or not _STUDY.match(study):
            raise Invalid("study is a lowercase slug of 3 to 63 characters")
        out["study"] = study
    return out


def _client() -> Any:
    import hanzo_research

    return hanzo_research.client()


def run(  # noqa: A001
    benchmark: str,
    model: str,
    arms: Sequence[str] | None = None,
    n: int | None = None,
    candidate: str | None = None,
    hypothesis: str | None = None,
    study: str | None = None,
    key: str | None = None,
    wait: bool = True,
) -> EvalRun:
    """`Eval.run` on the default client."""
    return _client().eval.run(benchmark, model, arms, n, candidate, hypothesis, study, key, wait)


def get(id: str) -> EvalRun:  # noqa: A002
    """`Eval.get` on the default client."""
    return _client().eval.get(id)


def wait(id: str, poll: float = 2.0, timeout: float | None = None) -> EvalRun:  # noqa: A001
    """`Eval.wait` on the default client."""
    return _client().eval.wait(id, poll=poll, timeout=timeout)
