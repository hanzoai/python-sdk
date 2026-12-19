"""Lightweight CLI entrypoint (``hanzo-wsp``) mirroring native Rust ``gen wsp`` subcommands."""

from __future__ import annotations

import sys
import json
import argparse
from typing import Sequence
from dataclasses import asdict

from . import __version__
from .wsp import OXFORD_STATIC_PROBES, mcp_tool_schemas
from .recursive_si import ABLATION_ARMS, CANONICAL_TRACKS


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="hanzo-wsp",
        description="Hanzo WSP — Sub-second Weight-Space Primitives, Autopilot & RecursiveSI v1 CLI",
    )
    parser.add_argument("--version", action="version", version=f"hanzo-wsp {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("mcp-schemas", help="Emit JSON-Schema MCP tool definitions for all WSP primitives")
    sub.add_parser("probes", help="List the 17 Oxford static spectral/backdoor oracle probes")
    sub.add_parser("tracks", help="List the 6 canonical RecursiveSI v1 tracks")
    sub.add_parser("arms", help="List the 6 canonical RecursiveSI v1 ablation arms")

    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "mcp-schemas":
        print(json.dumps(mcp_tool_schemas(), indent=2))
        return 0
    if args.command == "probes":
        print(json.dumps(list(OXFORD_STATIC_PROBES), indent=2))
        return 0
    if args.command == "tracks":
        print(json.dumps([asdict(spec) for spec in CANONICAL_TRACKS.values()], indent=2))
        return 0
    if args.command == "arms":
        print(json.dumps([asdict(spec) for spec in ABLATION_ARMS.values()], indent=2))
        return 0
    return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
