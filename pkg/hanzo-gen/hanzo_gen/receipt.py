"""Sealed test-set tasks and what a receipt may say about them.

Mirrors ``src/embedded/minimal/eval/sealed.rs``; ``spec/fixtures/receipt.json`` and
``spec/schema/eval-receipt.json`` are the contract.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from .suite import Task

SEALED = "sealed"


def any_sealed(tasks: Iterable[Task]) -> bool:
    return any(t.sealed for t in tasks)


def trainable(live: bool, verified: bool, builtin: bool, tasks: Iterable[Task]) -> bool:
    """Only a live run on an engine whose checkpoint was verified, of our own built-in suite with no
    sealed task, may feed training."""
    return live and verified and builtin and not any_sealed(tasks)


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
