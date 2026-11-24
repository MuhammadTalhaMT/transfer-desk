"""Spike: MCP Python SDK v2 server with one tool, listed and called in-process."""
import asyncio

from mcp.server.mcpserver import MCPServer

server = MCPServer("spike")


@server.tool()
def ping() -> str:
    """Health check."""
    return "pong"


async def main() -> None:
    tools = await server.list_tools()
    print("tools:", [t.name for t in tools])
    print("call:", await server.call_tool("ping", {}))


if __name__ == "__main__":
    asyncio.run(main())
