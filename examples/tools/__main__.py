"""tools — list the tools this key can reach.

``GET /v1/tool`` (operationId ``get_tool``), the catalog behind the
MCP surface: each entry is a tool name, its description and its input schema.

The JSON-RPC endpoint ``POST /v1/mcp`` is also available as
``OpenapiApi(api).post_mcp(MCPRequest(...))`` alongside tool dispatch via
``ToolApi(api).post_tool_call(ToolToolCall(...))``.

    python -m examples.tools
"""

from hanzoai.cloud import ToolApi
from examples.client import run, client


def main() -> None:
    with client() as api:
        catalog = ToolApi(api).get_tool()

    tools = catalog.tools or []
    print(f"{len(tools)} tools")
    for tool in tools[:20]:
        print(f"  {tool.name} — {tool.description or '(no description)'}")
    if len(tools) > 20:
        print(f"  … and {len(tools) - 20} more")


if __name__ == "__main__":
    run(main)
