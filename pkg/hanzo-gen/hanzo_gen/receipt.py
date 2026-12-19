"""Sealed test-set tasks and what a receipt may say about them.

Mirrors ``src/embedded/minimal/eval/sealed.rs``; ``spec/fixtures/receipt.json`` and
``spec/schema/eval-receipt.json`` are the contract.
"""

from __future__ import annotations

from typing import Any, Mapping, Iterable

from .suite import Task

SEALED = "sealed"


def any_sealed(tasks: Iterable[Task]) -> bool:
    return any(t.sealed for t in tasks)


def trainable(live: bool, verified: bool, builtin: bool, confined: bool, tasks: Iterable[Task]) -> bool:
    """Only a live run on an engine whose checkpoint was verified, of our own built-in suite with no
    sealed task, whose graders all ran in the kernel sandbox, may feed training."""
    return live and verified and builtin and confined and not any_sealed(tasks)


MAX_INFRA_PER_MILLE = 50


def outcome(passed: bool, request_ids: list[str], transport_error: bool) -> str:
    """``pass``, ``fail``, or ``infra_error``: the model was not measured (no answer, or no id to look it up by)."""
    if transport_error or not request_ids:
        return "infra_error"
    return "pass" if passed else "fail"


def check_infra_rate(infra: int, total: int) -> None:
    """Refuse a run whose infra errors are more than 5% of its tasks."""
    if total > 0 and infra * 1000 > total * MAX_INFRA_PER_MILLE:
        raise ValueError(f"{infra} of {total} tasks never reached the model (infra errors, more than {MAX_INFRA_PER_MILLE // 10}%)")


def check_contention_rate(contended: int, total: int) -> None:
    """Refuse a run whose contended samples (a busy host, or one that could not be measured) are more than 5% of its tasks."""
    if total > 0 and contended * 1000 > total * MAX_INFRA_PER_MILLE:
        raise ValueError(f"{contended} of {total} tasks ran on a contended or unmeasured host (more than {MAX_INFRA_PER_MILLE // 10}%)")


def scored(outcome_: str, invalidated: bool) -> bool:
    """Counts toward a rate: the model answered and the host was quiet."""
    return outcome_ != "infra_error" and not invalidated


def sample_trainable(run_trainable: bool, invalidated: bool, outcome_: str) -> bool:
    """A sample is trainable only if the run may feed training, its host was quiet, and the model answered."""
    return run_trainable and not invalidated and outcome_ != "infra_error"


def request_id(headers: list[tuple[str, str]], body: Mapping[str, Any]) -> str | None:
    """The id the serving side gave a model call: ``x-request-id``, ``x-hanzo-request-id``, else the body's ``id``."""
    for target in ("x-request-id", "x-hanzo-request-id"):
        for k, v in headers:
            if k.lower() == target and v.strip():
                return v.strip()
    value = body.get("id")
    return value.strip() if isinstance(value, str) and value.strip() else None


def conceal(task: Task, result: Mapping[str, Any]) -> dict[str, Any]:
    """The receipt row for a finished task: unchanged unless the task is sealed."""
    row = dict(result)
    if task.sealed:
        row["title"] = SEALED
        row["verifySummary"] = f"exit={row['verifyExitCode']}"
        if row.get("error") is not None:
            row["error"] = SEALED
    return row
