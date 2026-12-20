# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""`hanzo-py learn` — RSI Alpha Continuous Learning CLI bridge."""

from __future__ import annotations

import sys
from pathlib import Path

import click


def _load_run_cli():
    try:
        from hanzo_learn.cli import run_cli

        return run_cli
    except ImportError:
        pkg_dir = Path(__file__).resolve().parents[4] / "hanzo-learn"
        if pkg_dir.is_dir() and str(pkg_dir) not in sys.path:
            sys.path.insert(0, str(pkg_dir))
        from hanzo_learn.cli import run_cli

        return run_cli


@click.command(
    name="learn",
    context_settings={"ignore_unknown_options": True, "allow_extra_args": True},
    help="RSI Alpha Continuous Learning (status|skills|inspect|export|import|rollback|reset|budget).",
)
@click.pass_context
def learn_group(ctx: click.Context) -> None:
    """Delegate directly to `hanzo_learn.cli.run_cli` for a single source of truth."""
    run_cli = _load_run_cli()
    args = list(ctx.args)
    if ctx.obj and ctx.obj.get("json") and "--json" not in args:
        args.append("--json")
    code = run_cli(args)
    if code != 0:
        ctx.exit(code)
