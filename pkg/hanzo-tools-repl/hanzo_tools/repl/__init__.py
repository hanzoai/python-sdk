"""hanzo-tools-repl: Persistent stateful workspace REPL tool.

Canonical multi-language REPL (`py` default; `ts|js|rs|go|cpp|sh`, rejecting `"p"`).

Usage:
    repl = ReplTool()
    await repl.call(code="x = 21\nx * 2")                 # defaults to lang="py"
    await repl.call(code="x + 8")                         # persistent state
    await repl.call(code="'x' in globals()", reset=True)  # reset session
    await repl.call(lang="sh", code="echo ok")
"""

from .repl_tool import (
    DEFAULT_LANG,
    LANGUAGE_KERNELS,
    REPL_DESCRIPTION,
    REPL_INPUT_SCHEMA,
    REPL_LANGS,
    KernelManager,
    ReplTool,
    parse_repl_lang,
)

TOOLS = [ReplTool()]

__all__ = [
    "DEFAULT_LANG",
    "LANGUAGE_KERNELS",
    "REPL_DESCRIPTION",
    "REPL_INPUT_SCHEMA",
    "REPL_LANGS",
    "KernelManager",
    "ReplTool",
    "TOOLS",
    "parse_repl_lang",
]
