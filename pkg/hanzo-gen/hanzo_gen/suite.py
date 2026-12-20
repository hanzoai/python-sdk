"""Eval suite manifests and the verdict on a verifier run.

Mirrors ``parse_suite`` in ``src/embedded/minimal/eval/suites.rs`` and ``grade`` in
``eval/mod.rs``; ``spec/fixtures/eval.json`` and ``spec/schema/eval-task.json`` are the contract.
"""

from __future__ import annotations

import json
from typing import Any
from dataclasses import field, dataclass

from . import budget

DEFAULT_TIMEOUT_SECS = 60
_U32 = 0xFFFF_FFFF
_U64 = 0xFFFF_FFFF_FFFF_FFFF


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    category: str
    prompt: str
    verify_command: str
    setup_files: dict[str, str] = field(default_factory=dict)
    setup_script: str | None = None
    expected_stdout: str | None = None
    timeout_secs: int = DEFAULT_TIMEOUT_SECS
    max_steps: int | None = None
    sealed: bool = True
    verifier_files: tuple[str, ...] = ()
    grader_files: dict[str, str] = field(default_factory=dict)


def _need(raw: dict[str, Any], key: str, kind: type, default: Any = ...) -> Any:
    if key not in raw:
        if default is ...:
            raise ValueError(f"missing field `{key}`")
        return default
    value = raw[key]
    if kind is int:
        if type(value) is not int or not 0 <= value <= _U64:
            raise ValueError(f"field `{key}` must be an unsigned integer")
    elif not isinstance(value, kind):
        raise ValueError(f"field `{key}` has the wrong type")
    return value


def task(raw: Any) -> Task:
    """One manifest task; unknown fields are ignored, the known ones are typed strictly."""
    if not isinstance(raw, dict):
        raise ValueError("a task must be a JSON object")
    files = _need(raw, "setupFiles", dict, {})
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in files.items()):
        raise ValueError("`setupFiles` must map strings to strings")
    script = raw.get("setupScript")
    expected = raw.get("expectedStdout")
    for key, value in (("setupScript", script), ("expectedStdout", expected)):
        if value is not None and not isinstance(value, str):
            raise ValueError(f"field `{key}` has the wrong type")
    max_steps = None if raw.get("maxSteps") is None else _need(raw, "maxSteps", int)
    if max_steps is not None and max_steps > _U32:
        raise ValueError("field `maxSteps` must be an unsigned integer")
    verifier_files = _need(raw, "verifierFiles", list, [])
    if not all(isinstance(f, str) for f in verifier_files):
        raise ValueError("`verifierFiles` must be a list of strings")
    grader_files = _need(raw, "graderFiles", dict, {})
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in grader_files.items()):
        raise ValueError("`graderFiles` must map strings to strings")
    return Task(
        id=_need(raw, "id", str),
        title=_need(raw, "title", str),
        category=_need(raw, "category", str),
        prompt=_need(raw, "prompt", str),
        verify_command=_need(raw, "verifyCommand", str),
        setup_files=files,
        setup_script=script,
        expected_stdout=expected,
        timeout_secs=_need(raw, "timeoutSecs", int, DEFAULT_TIMEOUT_SECS),
        max_steps=max_steps,
        sealed=_need(raw, "sealed", bool, True),
        verifier_files=tuple(verifier_files),
        grader_files=grader_files,
    )


def is_contained(rel: str) -> bool:
    """A relative path with no ``..`` and no leading ``.``: what a setup file or a verifier file may be called."""
    parts = rel.split("/")
    return bool(rel) and not rel.startswith("/") and ".." not in parts and parts[0] != "."


def check_task(t: Task, origin: str) -> None:
    """A step limit, when given, of at least 1; setup and grader files inside the workspace, and every verifier file one the setup text can restore."""
    if t.max_steps is not None:
        budget.steps(t.max_steps, f"task `{t.id}` maxSteps")
    for key in t.setup_files:
        if not is_contained(key):
            raise ValueError(f"suite `{origin}` task `{t.id}` has setup file `{key}` outside the workspace")
    for key in t.grader_files:
        if not is_contained(key):
            raise ValueError(f"suite `{origin}` task `{t.id}` has grader file `{key}` outside the workspace")
    for rel in t.verifier_files:
        if rel not in t.setup_files:
            raise ValueError(f"suite `{origin}` task `{t.id}` names verifier file `{rel}` that is not one of its setup files")


def _reject(name: str) -> Any:
    raise ValueError(name)


def parse(raw: str, origin: str = "suite") -> list[Task]:
    """A JSON array, a single task, ``{"tasks": [...]}``, or JSONL; then the manifest rules:
    at least one task, every id non-empty and unique, every ``maxSteps`` at least 1 when given, every
    setup file inside the workspace and every verifier file one of the setup files. A task is sealed
    unless it says ``"sealed": false``."""
    text = raw.strip()
    if text.startswith("["):
        entries = json.loads(text, parse_constant=_reject)
        if not isinstance(entries, list):
            raise ValueError(f"parsing JSON array suite `{origin}`")
    else:
        try:
            whole = json.loads(text, parse_constant=_reject)
        except ValueError:
            entries = [json.loads(line, parse_constant=_reject) for line in text.split("\n") if line.strip()]
        else:
            entries = whole["tasks"] if isinstance(whole, dict) and "tasks" in whole else [whole]
            if not isinstance(entries, list):
                raise ValueError(f"parsing `tasks` array in `{origin}`")
    tasks = [task(e) for e in entries]
    if not tasks:
        raise ValueError(f"suite `{origin}` contains 0 tasks")
    seen: set[str] = set()
    for t in tasks:
        if not t.id.strip():
            raise ValueError(f"suite `{origin}` has a task with an empty id")
        if t.id in seen:
            raise ValueError(f"suite `{origin}` repeats task id `{t.id}`")
        seen.add(t.id)
        check_task(t, origin)
    return tasks


def grade(code: int, stdout: str, stderr: str, expected_stdout: str | None, marker: str = "") -> tuple[bool, str]:
    """Exit 0 and, when the task names one, stdout containing ``expected_stdout`` with ``{marker}`` read as
    ``marker``: a random string made for one grading and given to the grader on its stdin.
    The summary is ``exit=N`` plus the first 180 characters of stdout (stderr when stdout is empty)."""
    trimmed = stdout.strip()
    stdout_ok = expected_stdout is None or expected_stdout.replace("{marker}", marker) in trimmed
    shown = trimmed or stderr.strip()
    summary = f"exit={code}: {shown[:180]}" if shown else f"exit={code}"
    return code == 0 and stdout_ok, summary
