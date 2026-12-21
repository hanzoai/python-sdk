"""Who filed a measurement and where it ran: the agent, its model, its client, the machine.

One resolution for every write. A caller's own value always wins; the process fills only what
it can know. The person is never sent: the server reads it from the IAM principal.

    HANZO_AGENT_HARNESS   the agent (claude-code, codex, antigravity, gemini, hanzo-dev, cursor)
    HANZO_AGENT_MODEL     the model driving it
    HANZO_MCP_CLIENT      the client name@version
    HANZO_MACHINE         the machine (default: this host's short name)

With no HANZO_AGENT_HARNESS the agent is read from the process ancestry, so a CLI run by
Antigravity, Codex or Claude Code is attributed with nothing configured.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
from collections.abc import Callable, Mapping, MutableMapping
from dataclasses import dataclass
from importlib import metadata
from typing import Any

__all__ = ["Attribution", "PROTOCOL", "SCHEMA", "harness_of", "resolve"]

SCHEMA = "scientist/v1"
PROTOCOL = "agent-attribution-v1"
UNKNOWN = "unknown"

# Executable-name prefix -> harness. First match wins; names are compared in lower case.
_HARNESS = (
    ("claude", "claude-code"),
    ("codex", "codex"),
    ("antigravity", "antigravity"),
    ("agy", "antigravity"),
    ("gemini", "gemini"),
    ("cursor", "cursor"),
    ("hanzo-dev", "hanzo-dev"),
    ("hanzo-gen", "hanzo-dev"),
)


def harness_of(name: str) -> str:
    """The harness an executable or MCP client name belongs to, or "" when it is none of them."""
    n = os.path.basename(name or "").strip().lower()
    for prefix, harness in _HARNESS:
        if n.startswith(prefix):
            return harness
    return ""


def _parents() -> list[str]:
    """Executable names of this process's ancestors, nearest first."""
    out: list[str] = []
    pid = os.getppid()
    seen: set[int] = set()
    while pid > 1 and pid not in seen and len(out) < 24:
        seen.add(pid)
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
                stat = fh.read()
            name = stat[stat.index("(") + 1 : stat.rindex(")")]
            ppid = int(stat[stat.rindex(")") + 2 :].split()[1])
        except (OSError, ValueError):
            try:
                row = subprocess.run(
                    ["ps", "-o", "ppid=,comm=", "-p", str(pid)],
                    capture_output=True, text=True, timeout=5, check=False,
                ).stdout.split(None, 1)
                ppid, name = int(row[0]), row[1].strip()
            except (OSError, ValueError, IndexError, subprocess.SubprocessError):
                break
        out.append(name)
        pid = ppid
    return out


def _machine() -> str:
    return socket.gethostname().split(".")[0].strip().lower() or UNKNOWN


def _version() -> str:
    try:
        return metadata.version("hanzo-research")
    except metadata.PackageNotFoundError:
        return "0"


@dataclass(frozen=True)
class Attribution:
    harness: str
    model: str
    client: str
    machine: str

    def scientist(self) -> dict[str, str]:
        """The `scientist` object a queued job carries; the cloud adds the worker that ran it."""
        return {"agent_id": self.harness, "harness": self.harness, "model": self.model, "protocol": PROTOCOL}

    def by(self) -> str:
        """The `scientist/v1` envelope for a ledger row's `by` column, which correlate reads."""
        body = {
            "schema": SCHEMA,
            **self.scientist(),
            "mcp_client": self.client,
            "worker": self.machine,
            "source": "derived",
        }
        return json.dumps(body, separators=(",", ":"), sort_keys=True)

    def stamp(self, row: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
        """Fill the attribution a ledger row lacks; never overwrite one it has."""
        for key, value in (("agent_harness", self.harness), ("agent_model", self.model), ("mcp_client", self.client)):
            if not str(row.get(key) or "").strip():
                row[key] = value
        meta = row.get("meta")
        if isinstance(meta, MutableMapping) and not str(meta.get("machine") or "").strip():
            meta["machine"] = self.machine
        return row


def resolve(
    environ: Mapping[str, str] | None = None,
    parents: Callable[[], list[str]] | None = None,
) -> Attribution:
    env = os.environ if environ is None else environ

    def get(*names: str) -> str:
        for name in names:
            v = str(env.get(name, "")).strip()
            if v:
                return v
        return ""

    harness = get("HANZO_AGENT_HARNESS", "AGENT_HARNESS")
    if not harness and env.get("CLAUDECODE"):
        harness = "claude-code"
    if not harness:
        for name in (parents or _parents)():
            harness = harness_of(name)
            if harness:
                break
    return Attribution(
        harness=harness or UNKNOWN,
        model=get("HANZO_AGENT_MODEL", "AGENT_MODEL") or UNKNOWN,
        client=get("HANZO_MCP_CLIENT") or f"hanzo-research@{_version()}",
        machine=get("HANZO_MACHINE") or _machine(),
    )
