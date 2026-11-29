# API spike notes (24 Nov 2026)

Installed versions (uv.lock): anthropic 2.13.0, mcp 2.3.0, pulp 4.3.1, highspy 1.16.0, scikit-learn 1.9.1, duckdb 2.0.1, pydantic 2.14.4.

## MCP server (verified, `spikes/mcp_v2.py`)

```python
from mcp.server.mcpserver import MCPServer
server = MCPServer("transfer-decision-agent")

@server.tool()
def ping() -> str: ...

await server.list_tools()          # -> list of tools with .name
await server.call_tool("ping", {}) # -> result with .content and .structured_content
server.run(transport="stdio")
```

In-process tests: call `list_tools()` / `call_tool()` on the server object directly.

## Structured parse (signature verified offline; the live call was not run in the spike, as no API key was set)

```python
from anthropic import Anthropic
r = Anthropic().messages.parse(
    model="claude-sonnet-5-5", max_tokens=4096,
    system=..., messages=[{"role": "user", "content": text}],
    output_format=SpecModel,          # a Pydantic class
)
spec = r.parsed_output                # validated instance
u = r.usage                           # input_tokens, output_tokens,
                                      # cache_read_input_tokens, cache_creation_input_tokens
```

- `messages.parse` accepts `output_format` and `output_config` in anthropic 2.13.0.
- Live call not run in the spike: it needs `ANTHROPIC_API_KEY` set. Re-run `uv run python spikes/parse.py` once one is set.

## Models and prices (USD per million tokens, Anthropic list prices Nov 2026)

| Model | Input | Output | Cache read |
|---|---|---|---|
| claude-sonnet-5-5 (the spike's first choice for parse, explain) | 2.00 | 10.00 | 0.10 |
| claude-haiku-5-5 (candidate for parse if eval holds) | 0.10 | 0.50 | not listed |
| claude-opus-5-5 | 4.00 | 20.00 | 0.20 |

Source: Anthropic's published API pricing, as of 2026-11-03. Cost per run in the app is computed from `usage` with these prices (`backend/config.py`).

Since the spike: the shipped config switched parse and explain to `claude-opus-5-5`; see `backend/config.py`.
