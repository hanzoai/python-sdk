"""Contract loader & verifier for `hanzo config schema --format python-sdk` (CLI v8.6.0+)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
from typing import Any, Mapping

__all__ = [
    "FORBIDDEN_LEGACY_TOKENS",
    "REQUIRED_TOP_LEVEL_COMMANDS",
    "load_cli_operation_manifest",
    "verify_python_sdk_manifest",
]

FORBIDDEN_LEGACY_TOKENS: tuple[str, ...] = (
    "/v1/" + "workflow",
    "gpu" + "-jobs",
    "science" + ".watch",
    "factory" + ".git",
    "factory" + ".ci",
)

REQUIRED_TOP_LEVEL_COMMANDS: tuple[str, ...] = (
    "dev",
    "factory",
    "git",
    "ci",
    "cd",
    "science",
    "model",
    "data",
    "memory",
    "agent",
    "compute",
    "cloud",
    "auth",
    "config",
    "run",
    "ps",
    "logs",
    "watch",
    "stop",
    "resume",
    "retry",
    "inspect",
    "login",
    "init",
    "link",
    "doctor",
)


def load_cli_operation_manifest(cli_bin: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Invoke `hanzo config schema --format python-sdk` and return the parsed JSON manifest."""
    binary = str(cli_bin) if cli_bin is not None else str(Path.home() / ".local" / "bin" / "hanzo")
    proc = subprocess.run(
        [binary, "config", "schema", "--format", "python-sdk"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    data = json.loads(proc.stdout)
    if not isinstance(data, dict):
        raise ValueError("python-sdk operation manifest must be a JSON object")
    return data


def verify_python_sdk_manifest(
    manifest: Mapping[str, Any],
    *,
    require_canonical_top_commands: bool = False,
) -> dict[str, Any]:
    """Validate a `hanzo config schema --format python-sdk` manifest against v8.6.0 parity invariants."""
    if manifest.get("schemaVersion") != "1.0.0":
        raise ValueError(f"unexpected schemaVersion: {manifest.get('schemaVersion')!r}")
    if manifest.get("sdk") != "hanzo-python":
        raise ValueError(f"unexpected sdk target: {manifest.get('sdk')!r}")

    ops = manifest.get("operations")
    if not isinstance(ops, list) or not ops:
        raise ValueError("manifest.operations must be a non-empty list")

    declared_count = manifest.get("operationCount")
    if declared_count != len(ops):
        raise ValueError(f"operationCount ({declared_count}) != len(operations) ({len(ops)})")

    serialized = json.dumps(manifest, separators=(",", ":"))
    for token in FORBIDDEN_LEGACY_TOKENS:
        if token in serialized:
            raise ValueError(f"forbidden legacy token {token!r} leaked into python-sdk manifest")

    seen_ids: set[str] = set()
    top_commands: set[str] = set()
    routes: set[str] = set()
    for op in ops:
        if not isinstance(op, Mapping):
            raise ValueError("each operation entry must be a JSON object")
        op_id = op.get("operationId")
        if not isinstance(op_id, str) or not op_id.strip():
            raise ValueError("operationId must be a non-empty string")
        if op_id in seen_ids:
            raise ValueError(f"duplicate operationId: {op_id!r}")
        seen_ids.add(op_id)

        cmd = op.get("command")
        if not isinstance(cmd, list) or len(cmd) < 2 or cmd[0] != "hanzo":
            raise ValueError(f"operation {op_id!r} has invalid command vector: {cmd!r}")
        top_commands.add(str(cmd[1]))

        route = op.get("route")
        if route is not None:
            if not isinstance(route, str) or not route.startswith("/v1/"):
                raise ValueError(f"operation {op_id!r} has non-/v1/ route: {route!r}")
            routes.add(route)

        schema = op.get("inputSchema")
        if not isinstance(schema, Mapping) or schema.get("type") != "object":
            raise ValueError(f"operation {op_id!r} must declare object inputSchema")

    if require_canonical_top_commands:
        missing = sorted(set(REQUIRED_TOP_LEVEL_COMMANDS) - top_commands)
        if missing:
            raise ValueError(f"missing canonical top-level commands: {missing}")

    return {
        "operationCount": len(seen_ids),
        "routeCount": len(routes),
        "topCommands": sorted(top_commands),
    }
