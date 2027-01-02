"""Enhanced MCP server with automatic context normalization.

This module provides an enhanced FastMCP server that automatically
applies context normalization to all registered tools.
"""

import asyncio
import json
import logging
import sys
from io import TextIOWrapper
from typing import Any, Callable

import anyio
from mcp.server import FastMCP
from mcp.server.stdio import stdio_server
from mcp.types import TextContent

from hanzo_mcp.tools.common.decorators import with_context_normalization
from hanzo_mcp.tools.jobs import SCHEMA as JOBS
from hanzo_mcp.tools.msg import SCHEMA as MSG, put_first, seat

logger = logging.getLogger(__name__)

#: Registered name -> the name every Hanzo MCP lists it under. The old one is still answered.
LISTED = {"exec": "shell"}


class Written:
    """stdout, telling ``written`` what has been flushed to it."""

    def __init__(self, out: Any, written: Callable[[str], None]) -> None:
        self.out, self.written, self.pending = out, written, ""

    async def write(self, text: str) -> None:
        await self.out.write(text)
        self.pending += text

    async def flush(self) -> None:
        await self.out.flush()
        text, self.pending = self.pending, ""
        self.written(text)


class EnhancedFastMCP(FastMCP):
    """Enhanced FastMCP server with automatic context normalization.

    This server automatically wraps all tool registrations with context
    normalization, ensuring that tools work properly when called externally
    with serialized context parameters.
    """

    async def list_tools(self) -> list[Any]:
        """The tools, under their listed names. A client asks this as it connects, which is
        when the session enters the ``msg`` directory."""
        await self._join()
        tools = await super().list_tools()
        names = {t.name for t in tools}
        listed = []
        for t in tools:
            # No output schema is declared, as in the other servers: a result is its content
            # blocks, and a client shows its model those.
            update: dict[str, Any] = {"outputSchema": None}
            if t.name in LISTED and LISTED[t.name] not in names:
                update["name"] = LISTED[t.name]
            for schema in (MSG, JOBS):
                if t.name == schema["name"]:
                    update["inputSchema"] = schema["inputSchema"]
            listed.append(t.model_copy(update=update))
        return listed

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        """Run a tool, and set first on its result what messages have arrived by the time it is done."""
        for registered, listed in LISTED.items():
            if name == listed and self._tool_manager.get_tool(name) is None:
                name = registered
        ack = seat().due()
        if ack is not None:
            # One request beside this call; nothing waits for it.
            task = asyncio.create_task(asyncio.to_thread(seat().fetch, ack))
            self._fetching.add(task)
            task.add_done_callback(self._fetching.discard)
        result = await super().call_tool(name, arguments)
        content = result[0] if isinstance(result, tuple) else result
        if isinstance(content, dict):
            content = [TextContent(type="text", text=json.dumps(content))]
        content = list(content)
        mail = seat().carry()
        return content if mail is None else put_first(content, mail[0])

    async def _join(self) -> None:
        """Enter the directory under the client's name. Only a stdio server has a mailbox."""
        if not self._stdio or seat().client is not None:
            return
        try:
            params = self.get_context().session.client_params
        except (LookupError, ValueError):
            return
        seat().connect(params.clientInfo.name if params else "")
        try:
            await asyncio.to_thread(seat().join)
        except Exception as e:  # the server works without a directory; `msg` says why
            logger.debug("msg: not listed: %s", e)

    async def run_stdio_async(self) -> None:
        """As FastMCP's, with stdout watched so a message counts as shown only once written."""
        self._stdio = True
        out = anyio.wrap_file(TextIOWrapper(sys.stdout.buffer, encoding="utf-8"))
        async with stdio_server(stdout=Written(out, seat().written)) as (read_stream, write_stream):
            await self._mcp_server.run(read_stream, write_stream, self._mcp_server.create_initialization_options())

    def _join(self) -> None:
        """Register with the client's name. Without a connected client there is no session."""
        if seat().me is not None:
            return
        try:
            params = self.get_context().session.client_params
        except (LookupError, ValueError):
            return
        try:
            seat().join(params.clientInfo.name if params else "")
            atexit.register(seat().leave)
        except Exception as e:  # the server works without a directory; `msg` says why
            logger.warning("msg: not listed: %s", e)

    _stdio = False
    _fetching: set = set()

    def tool(self, name: str | None = None, description: str | None = None) -> Callable:
        """Enhanced tool decorator that includes automatic context normalization.

        Args:
            name: Tool name (defaults to function name)
            description: Tool description

        Returns:
            Decorator function that registers the tool with context normalization
        """
        # Get the original decorator from parent class
        original_decorator = super().tool(name=name, description=description)

        # Create our enhanced decorator
        def enhanced_decorator(func: Callable) -> Callable:
            # Apply context normalization first
            # Check if function has ctx parameter
            import inspect

            sig = inspect.signature(func)
            if "ctx" in sig.parameters:
                normalized_func = with_context_normalization(func)
            else:
                normalized_func = func

            # Then apply the original decorator
            return original_decorator(normalized_func)

        return enhanced_decorator


def create_enhanced_server(name: str = "hanzo") -> EnhancedFastMCP:
    """Create an enhanced MCP server with automatic context normalization.

    Args:
        name: Server name

    Returns:
        Enhanced FastMCP server instance
    """
    return EnhancedFastMCP(name)
