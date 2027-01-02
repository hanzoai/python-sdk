"""Enhanced MCP server with automatic context normalization.

This module provides an enhanced FastMCP server that automatically
applies context normalization to all registered tools.
"""

import atexit
import logging
from typing import Any, Callable

from mcp.server import FastMCP

from hanzo_mcp.tools.common.decorators import with_context_normalization
from hanzo_mcp.tools.msg import seat, stamp

logger = logging.getLogger(__name__)

#: Registered name -> the name every Hanzo MCP lists it under. The old one is still answered.
LISTED = {"exec": "shell"}


class EnhancedFastMCP(FastMCP):
    """Enhanced FastMCP server with automatic context normalization.

    This server automatically wraps all tool registrations with context
    normalization, ensuring that tools work properly when called externally
    with serialized context parameters.
    """

    async def list_tools(self) -> list[Any]:
        """The tools, under their listed names. A client asks this as it connects, which is
        when the session enters the ``msg`` directory."""
        self._join()
        tools = await super().list_tools()
        names = {t.name for t in tools}
        return [
            t.model_copy(update={"name": LISTED[t.name]}) if t.name in LISTED and LISTED[t.name] not in names else t
            for t in tools
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        """Run a tool, busy while it runs, and say in its result how many messages wait."""
        self._join()
        tool_manager = self._tool_manager
        for registered, listed in LISTED.items():
            if name == listed and tool_manager.get_tool(name) is None:
                name = registered
        with seat().busy():
            result = await super().call_tool(name, arguments)
        unread = seat().unread()
        if not unread:
            return result
        content, structured = result if isinstance(result, tuple) else (result, None)
        if isinstance(content, dict):
            return result
        content = list(content)
        stamped = stamp(content, unread)
        if structured is None:
            return stamped
        if content and structured.get("result") == getattr(content[0], "text", None):
            structured = {**structured, "result": stamped[0].text}
        return stamped, structured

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
