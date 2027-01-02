"""``who``: the sessions of one organization that are here. ``schema/who.json`` is a copy of
hanzoai/mcp's, which defines the tool; the Rust and TypeScript servers do the same. Each session
keeps its own card on the bus (``msg``); this reads them.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any, final, override

from mcp.server.fastmcp import Context as MCPContext

from hanzo_mcp.tools.common.base import BaseTool
from hanzo_mcp.tools.msg import envelope, seat, who

SCHEMA: dict[str, Any] = json.loads((Path(__file__).parents[1] / "schema" / "who.json").read_text(encoding="utf-8"))


def answer() -> str:
    """One ``who`` call, answered in the shared ``{ok,data,error,meta}`` envelope."""
    return envelope("who", lambda: {"self": seat().join(), "who": [asdict(p) for p in who()]})


@final
class WhoTool(BaseTool):
    """The sessions of one organization that are here."""

    @property
    @override
    def name(self) -> str:
        return SCHEMA["name"]

    @property
    @override
    def description(self) -> str:
        return SCHEMA["description"]

    @override
    async def call(self, ctx: MCPContext, **params: Any) -> str:
        return await asyncio.to_thread(answer)

    def register(self, mcp_server: Any) -> None:
        inst = self

        @mcp_server.tool(name="who", description=self.description)
        async def who(ctx: MCPContext = None) -> str:
            return await inst.call(ctx)
