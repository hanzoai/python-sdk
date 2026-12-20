"""The language-neutral harness spec, vendored from hanzoai/gen ``spec/`` and pinned by hash.

``spec/`` here is a byte-for-byte copy of the directory of the same name in hanzoai/gen
at the commit named in ``spec/ORIGIN``. ``digest()`` is SHA-256 over the manifest of
every file but ``DIGEST`` and ``ORIGIN`` (``<sha256>  <path>\\n`` per file, sorted by path); the tests
pin the value below, so editing a fixture, or syncing a new copy, fails until the pin moves.
"""

from __future__ import annotations

import re
import json
import hashlib
from typing import Any
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "spec"

PINNED_DIGEST = "50d908420e10662086a7d6cb19b1295cf1b43e2f78ffb373d6a4ea3b9a58feeb"


def digest(root: Path = ROOT) -> str:
    lines = []
    files = {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file() and p.name not in ("DIGEST", "ORIGIN")}
    for rel in sorted(files):
        lines.append(f"{hashlib.sha256(files[rel].read_bytes()).hexdigest()}  {rel}\n")
    return hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()


def fixture(name: str) -> dict[str, Any]:
    return json.loads((ROOT / "fixtures" / f"{name}.json").read_text(encoding="utf-8"))


def read_data(name: str) -> dict[str, Any]:
    """A reference data file of ``spec/`` (decontamination checkers, baselines, plausibility floors)."""
    return json.loads((ROOT / f"{name}.json").read_text())


def schema(name: str) -> dict[str, Any]:
    return json.loads((ROOT / "schema" / f"{name}.json").read_text(encoding="utf-8"))


def _is(value: Any, kind: str) -> bool:
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    if kind == "string":
        return isinstance(value, str)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "integer":
        return type(value) is int or (type(value) is float and value.is_integer())
    if kind == "number":
        return type(value) in (int, float)
    if kind == "null":
        return value is None
    raise ValueError(f"unsupported schema type `{kind}`")


_PATTERN = re.compile(r"\^\[([^\]]+)\]\{(\d+)\}\$")


def _pattern_matches(pattern: str, value: str) -> bool:
    """``^[<class>]{<n>}$``: exactly ``n`` characters from the class; the one pattern form the spec uses."""
    shape = _PATTERN.fullmatch(pattern)
    if shape is None:
        raise ValueError(f"unsupported schema pattern `{pattern}`")
    return re.fullmatch(f"[{shape.group(1)}]{{{shape.group(2)}}}", value) is not None


def check(instance: Any, sch: dict[str, Any], at: str = "$") -> list[str]:
    """The violations of ``instance`` against the subset of JSON Schema the spec uses:
    ``type``, ``const``, ``enum``, ``required``, ``properties``, ``additionalProperties: false``,
    ``items``, ``minimum``, ``maximum``, ``exclusiveMinimum``, ``minLength``, ``maxLength``, ``minItems``, ``pattern``,
    ``not``, ``allOf``, ``if``/``then``/``else`` and ``$ref`` to ``#/$defs/<name>``. ``pattern`` is the one form
    ``^[<class>]{<n>}$``; any other pattern, type or ``$ref`` is a violation, never a pass."""
    return _walk(sch, instance, sch, at)


def _num(instance: Any) -> bool:
    return isinstance(instance, (int, float)) and not isinstance(instance, bool)


def _walk(root: dict[str, Any], instance: Any, sch: dict[str, Any], at: str) -> list[str]:
    bad: list[str] = []
    if "$ref" in sch:
        name = sch["$ref"].removeprefix("#/$defs/") if sch["$ref"].startswith("#/$defs/") else None
        target = root.get("$defs", {}).get(name) if name else None
        return _walk(root, instance, target, at) if target is not None else [f"{at}: spec error, unknown $ref {sch['$ref']}"]
    if "type" in sch:
        kinds = sch["type"] if isinstance(sch["type"], list) else [sch["type"]]
        for k in kinds:
            if k not in ("object", "array", "string", "boolean", "integer", "number", "null"):
                return [f"{at}: spec error, unsupported type {k}"]
        if not any(_is(instance, k) for k in kinds):
            return [f"{at}: expected {sch['type']}"]
    if "const" in sch and instance != sch["const"]:
        bad.append(f"{at}: expected {sch['const']!r}")
    if "enum" in sch and instance not in sch["enum"]:
        bad.append(f"{at}: not one of {sch['enum']}")
    if _num(instance):
        if "minimum" in sch and instance < sch["minimum"]:
            bad.append(f"{at}: below the minimum")
        if "maximum" in sch and instance > sch["maximum"]:
            bad.append(f"{at}: above the maximum")
        if "exclusiveMinimum" in sch and instance <= sch["exclusiveMinimum"]:
            bad.append(f"{at}: not above the exclusive minimum")
    if isinstance(instance, str):
        if len(instance) < sch.get("minLength", 0):
            bad.append(f"{at}: too short")
        if len(instance) > sch.get("maxLength", len(instance)):
            bad.append(f"{at}: too long")
        if "pattern" in sch:
            shape = _PATTERN.fullmatch(sch["pattern"])
            if shape is None:
                bad.append(f"{at}: spec error, unsupported pattern {sch['pattern']}")
            elif not _pattern_matches(sch["pattern"], instance):
                bad.append(f"{at}: does not match {sch['pattern']}")
    if isinstance(instance, dict):
        props = sch.get("properties", {})
        bad += [f"{at}.{k}: required" for k in sch.get("required", []) if k not in instance]
        if sch.get("additionalProperties") is False:
            bad += [f"{at}.{k}: not allowed" for k in instance if k not in props]
        for k, sub in props.items():
            if k in instance:
                bad += _walk(root, instance[k], sub, f"{at}.{k}")
    if isinstance(instance, list):
        if len(instance) < sch.get("minItems", 0):
            bad.append(f"{at}: too few items")
        if "items" in sch:
            for i, item in enumerate(instance):
                bad += _walk(root, item, sch["items"], f"{at}[{i}]")
    if "not" in sch and not _walk(root, instance, sch["not"], at):
        bad.append(f"{at}: matches what the schema forbids")
    for sub in sch.get("allOf", []):
        bad += _walk(root, instance, sub, at)
    if "if" in sch:
        branch = "then" if not _walk(root, instance, sch["if"], at) else "else"
        if branch in sch:
            bad += _walk(root, instance, sch[branch], at)
    return bad
