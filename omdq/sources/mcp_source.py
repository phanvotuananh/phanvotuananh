"""Talk to OpenMetadata through the MCP protocol itself.

This is the fallback for an environment where the MCP server is reachable but
the REST API is not. It is slower than a REST sweep: MCP tool calls page in
small batches and each response is JSON re-encoded inside a text block.

Tool names differ between OpenMetadata releases, so the client asks the server
what it offers and matches against known search/list tools rather than
hard-coding one.

Requires the ``mcp`` package: ``pip install 'omdq[mcp]'``.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterator, List, Optional

from ..mcp_config import OpenMetadataConnection
from ..models import ColumnRecord
from .base import Source, SourceError
from .file_source import records_from_any

SEARCH_TOOL_NAMES = (
    "search_metadata",
    "search_entities",
    "search",
    "list_tables",
    "get_tables",
)
LIMIT_KEYS = ("limit", "size", "page_size", "pageSize")
OFFSET_KEYS = ("from", "offset", "page", "after")
QUERY_KEYS = ("query", "q", "search_query", "keyword")
TYPE_KEYS = ("entity_type", "entityType", "index", "type")


class McpSource(Source):
    """Column records fetched via MCP tool calls."""

    def __init__(
        self,
        connection: OpenMetadataConnection,
        page_size: int = 100,
        max_tables: Optional[int] = None,
        tool: Optional[str] = None,
        timeout: float = 120.0,
        progress: Optional[callable] = None,
    ) -> None:
        self.connection = connection
        self.name = f"mcp:{connection.server_name}"
        self.page_size = page_size
        self.max_tables = max_tables
        self.tool_override = tool
        self.timeout = timeout
        self.progress = progress
        self.tables_seen = 0

    def records(self) -> Iterator[ColumnRecord]:
        import asyncio

        queue: List[ColumnRecord] = []

        async def run() -> None:
            async with _open_session(self.connection, self.timeout) as session:
                tool_name, schema = await _pick_tool(session, self.tool_override)
                offset = 0
                while True:
                    args = _build_args(schema, self.page_size, offset)
                    result = await session.call_tool(tool_name, args)
                    payload = _decode(result)
                    batch = list(records_from_any(payload))
                    if not batch:
                        return
                    queue.extend(batch)
                    tables = {r.table_fqn for r in batch}
                    self.tables_seen += len(tables)
                    if self.progress:
                        self.progress(self.tables_seen)
                    if self.max_tables and self.tables_seen >= self.max_tables:
                        return
                    offset += self.page_size

        asyncio.run(run())
        yield from queue


def _open_session(connection: OpenMetadataConnection, timeout: float):
    try:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
    except ImportError as exc:
        raise SourceError(
            "MCP transport needs the 'mcp' package: pip install 'omdq[mcp]'. "
            "Or scan over REST instead, which is the faster path anyway: "
            "drop --transport mcp."
        ) from exc

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def session_ctx():
        if connection.url:
            from mcp.client.streamable_http import streamablehttp_client

            async with streamablehttp_client(
                connection.url, headers=connection.headers or None
            ) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    yield session
        else:
            if not connection.command:
                raise SourceError(
                    f"MCP server {connection.server_name!r} has neither a url nor a command"
                )
            params = StdioServerParameters(
                command=connection.command,
                args=connection.args,
                env=connection.env or None,
            )
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    yield session

    return session_ctx()


async def _pick_tool(session, override: Optional[str]):
    listed = await session.list_tools()
    tools = {t.name: t for t in listed.tools}
    if override:
        if override not in tools:
            raise SourceError(
                f"tool {override!r} not offered; server has: {sorted(tools)}"
            )
        return override, _schema(tools[override])
    for name in SEARCH_TOOL_NAMES:
        if name in tools:
            return name, _schema(tools[name])
    for name in tools:
        low = name.lower()
        if "search" in low or "table" in low:
            return name, _schema(tools[name])
    raise SourceError(
        f"no search-like tool on the MCP server; it offers: {sorted(tools)}. "
        "Pass --mcp-tool NAME."
    )


def _schema(tool) -> Dict[str, Any]:
    return getattr(tool, "inputSchema", None) or {}


def _build_args(schema: Dict[str, Any], limit: int, offset: int) -> Dict[str, Any]:
    """Fill in whichever paging parameter names this server's tool uses."""
    props = (schema or {}).get("properties") or {}
    args: Dict[str, Any] = {}
    for key in QUERY_KEYS:
        if key in props:
            args[key] = "*"
            break
    for key in TYPE_KEYS:
        if key in props:
            args[key] = "table"
            break
    for key in LIMIT_KEYS:
        if key in props:
            args[key] = limit
            break
    for key in OFFSET_KEYS:
        if key in props:
            args[key] = offset
            break
    for name, spec in props.items():
        if name in args:
            continue
        if name in (schema.get("required") or []):
            args[name] = "" if (spec or {}).get("type") == "string" else None
    return args


def _decode(result) -> Any:
    """MCP returns content blocks; the useful payload is JSON inside text."""
    payloads: List[Any] = []
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if not text:
            continue
        try:
            payloads.append(json.loads(text))
        except json.JSONDecodeError:
            continue
    structured = getattr(result, "structuredContent", None)
    if structured:
        payloads.append(structured)
    if not payloads:
        return []
    return payloads[0] if len(payloads) == 1 else payloads
