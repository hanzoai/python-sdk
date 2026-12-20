"""`eval`: the cloud scores, no client does. Two routes, `POST /v1/eval/runs` and `GET /v1/eval/runs/{id}`.

    from hanzo_research import eval

    run = eval.run("gpqa-diamond", "zen7", arms=["claude-sonnet"], n=100)
    print(run.status, run.arms[0].accuracy, run.paired and run.paired.mcnemar_p)

A scored run has one producer, the eval service. It picks the items from its own registry,
sends them to a worker, grades the completions with a grader pinned at a commit, and files the
run and its receipt in the ledger on its own clock. This module can name a benchmark, a model,
the arms to pair it with and HOW MANY items. It cannot send an item, a prompt, an expected
answer, a completion, a score, or a time: there is no parameter that takes one, and an arm
that carries any key but `model` and `provider` is refused here before a request is made.

The caller's own IAM credential acts, billed to the caller's org, exactly as `Research` does.
A read never carries an item, a prompt, an expected answer or a completion either: only the
counts, the interval, the served identity and the flags the server derived.
"""

from __future__ import annotations

import re
import time
from typing import Any, Mapping, Sequence
from dataclasses import field, dataclass

from .wire import Wire
from .errors import Error, Invalid
from .transport import Transport

__all__ = ["Eval", "EvalRun", "Arm", "Served", "Paired", "Ledger", "Flags", "run", "get", "wait", "TERMINAL"]

# A run no longer moves once it says one of these.
TERMINAL = ("complete", "partial", "failed")

_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_ARM_KEYS = ("model", "provider")


@dataclass
class Served(Wire):
    """What served an arm, as the server verified it: its kind, the digest of its served identity and,
    to an internal caller only, the identity itself. A customer reads kind and digest."""

    kind: str = ""  # engine | provider
    digest: str = ""  # SHA-256 over the canonical JSON of the served-identity sum type
    identity: dict[str, Any] | None = None


@dataclass
class Arm(Wire):
    """One model's side of a run: who served it, how many items it answered and how many it got right."""

    name: str = ""
    model: str = ""  # the SKU asked for
    kind: str = ""  # engine | provider
    served: Served = field(default_factory=Served)
    attested: bool = False
    n: int = 0  # items asked
    answered: int = 0  # items answered and attested
    k: int = 0  # items graded correct
    accuracy: float | None = None
    lo: float | None = None  # Wilson 95% interval
    hi: float | None = None


@dataclass
class Paired(Wire):
    """Two arms over the same items: the four cells and the exact McNemar p."""

    a: str = ""
    b: str = ""
    both_correct: int = 0
    a_only: int = 0
    b_only: int = 0
    neither: int = 0
    mcnemar_p: float | None = None


@dataclass
class Ledger(Wire):
    """Where the ledger filed it: the run ids and the receipt, both the server's."""

    runs: list[str] = field(default_factory=list)
    receipt: str = ""


@dataclass
class Flags(Wire):
    """What the server derived. None is not known, never false."""

    sealed: bool | None = None
    signed: bool | None = None
    attested: bool | None = None
    holdout_blind: bool | None = None
    provenance_clean: bool | None = None


@dataclass
class EvalRun(Wire):
    """One eval run as the service answers it."""

    id: str = ""
    status: str = ""  # queued | running | complete | partial | failed
    benchmark: str = ""
    created_at: str = ""  # the server's clock
    n: int = 0
    arms: list[Arm] = field(default_factory=list)
    paired: Paired | None = None
    ledger: Ledger = field(default_factory=Ledger)
    flags: Flags = field(default_factory=Flags)

    @property
    def done(self) -> bool:
        return self.status in TERMINAL


class Eval:
    """The eval service on one credential and org (`Research().eval`, or the module functions)."""

    def __init__(self, transport: Transport):
        self.http = transport

    def run(
        self,
        benchmark: str,
        model: str,
        arms: Sequence[str | Mapping[str, str]] | None = None,
        n: int | None = None,
        candidate: str | None = None,
        hypothesis: str | None = None,
        wait: bool = True,
        poll: float = 2.0,
        timeout: float | None = None,
    ) -> EvalRun:
        """Start a run of `benchmark` on `model`, paired with each of `arms`, and wait for it.

        `arms` are more models over the same items: a model id, or `{"model": id, "provider": name}`.
        `n` is how many items; which ones is the server's. `candidate` and `hypothesis` are the
        `sha256:<hex>` ids of records the ledger already holds, never a claim: the ledger derives
        `holdout_blind` and `provenance_clean` itself. With `wait=False` the answer is the
        acknowledgement (id and status); otherwise this polls every `poll` seconds until the
        run is complete, partial or failed, and gives up only if `timeout` is set.
        """
        ack = self.http.post("/v1/eval/runs", body(benchmark, model, arms, n, candidate, hypothesis))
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
        """Poll a run until it is complete, partial or failed."""
        end = None if timeout is None else time.monotonic() + timeout
        while True:
            got = self.get(id)
            if got.done:
                return got
            if end is not None and time.monotonic() >= end:
                raise Error(f"run {id} is still {got.status} after {timeout}s", 0, "GET", f"/v1/eval/runs/{id}")
            time.sleep(poll)


def body(
    benchmark: str,
    model: str,
    arms: Sequence[str | Mapping[str, str]] | None = None,
    n: int | None = None,
    candidate: str | None = None,
    hypothesis: str | None = None,
) -> dict[str, Any]:
    """The request body of a run: only what this module may say, checked before it is sent."""
    for name, v in (("benchmark", benchmark), ("model", model)):
        if not isinstance(v, str) or not v.strip():
            raise Invalid(f"{name} is a non-empty string")
    out: dict[str, Any] = {"benchmark": benchmark.strip(), "model": model.strip()}
    if arms:
        out["arms"] = [_arm(a) for a in arms]
    if n is not None:
        if isinstance(n, bool) or not isinstance(n, int) or n < 1:
            raise Invalid("n is how many items: a positive integer")
        out["n"] = n
    for name, v in (("candidate", candidate), ("hypothesis", hypothesis)):
        if v is not None:
            if not isinstance(v, str) or not _DIGEST.match(v):
                raise Invalid(f"{name} is the sha256:<64 hex> id of a record the ledger holds")
            out[name] = v
    return out


def _arm(a: str | Mapping[str, str]) -> dict[str, str]:
    if isinstance(a, str):
        a = {"model": a}
    if not isinstance(a, Mapping) or set(a) - set(_ARM_KEYS) or not str(a.get("model") or "").strip():
        raise Invalid("an arm is a model id, or a mapping of `model` and optionally `provider`: nothing else")
    arm = {"model": str(a["model"]).strip()}
    if a.get("provider"):
        arm["provider"] = str(a["provider"]).strip()
    return arm


def _client() -> Any:
    import hanzo_research

    return hanzo_research.client()


def run(  # noqa: A001
    benchmark: str,
    model: str,
    arms: Sequence[str | Mapping[str, str]] | None = None,
    n: int | None = None,
    candidate: str | None = None,
    hypothesis: str | None = None,
    wait: bool = True,
) -> EvalRun:
    """`Eval.run` on the default client."""
    return _client().eval.run(benchmark, model, arms, n, candidate, hypothesis, wait)


def get(id: str) -> EvalRun:  # noqa: A002
    """`Eval.get` on the default client."""
    return _client().eval.get(id)


def wait(id: str, poll: float = 2.0, timeout: float | None = None) -> EvalRun:  # noqa: A001
    """`Eval.wait` on the default client."""
    return _client().eval.wait(id, poll=poll, timeout=timeout)
