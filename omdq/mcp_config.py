"""Read connection details for OpenMetadata out of an ``mcp.json``.

An MCP config already holds everything a scan needs: where the server is and
which token to present. Rather than asking for the same details twice, omdq
reads them straight out of the file, whether the entry is a stdio server with
environment variables or an HTTP server with an ``Authorization`` header.

The MCP protocol itself is request/response over a single session, which is a
poor fit for sweeping millions of columns, so the discovered credentials are
used against the REST API for the actual scan. Set ``--transport mcp`` to
force protocol calls instead.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

SERVER_CONTAINERS = ("mcpServers", "servers", "mcp_servers")

HOST_ENV_KEYS = (
    "OPENMETADATA_HOST_PORT",
    "OPENMETADATA_SERVER_URL",
    "OPENMETADATA_URL",
    "OPENMETADATA_HOST",
    "OM_HOST_PORT",
    "METADATA_HOST_PORT",
)
TOKEN_ENV_KEYS = (
    "OPENMETADATA_JWT_TOKEN",
    "OPENMETADATA_TOKEN",
    "OPENMETADATA_API_TOKEN",
    "OM_JWT_TOKEN",
)

_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}|\$([A-Za-z_][A-Za-z0-9_]*)")


class McpConfigError(ValueError):
    """Raised when an mcp.json cannot supply an OpenMetadata connection."""


@dataclass
class OpenMetadataConnection:
    host_port: str
    token: Optional[str] = None
    server_name: str = ""
    transport: str = "stdio"
    url: Optional[str] = None
    command: Optional[str] = None
    args: List[str] = field(default_factory=list)
    env: Dict[str, str] = field(default_factory=dict)
    headers: Dict[str, str] = field(default_factory=dict)
    verify_ssl: bool = True

    def redacted(self) -> Dict[str, Any]:
        return {
            "server_name": self.server_name,
            "transport": self.transport,
            "host_port": self.host_port,
            "token": _mask(self.token),
        }


def expand(value: Any, environ: Optional[Dict[str, str]] = None) -> Any:
    """Expand ``${VAR}``, ``${VAR:-default}`` and ``$VAR`` from the environment."""
    if not isinstance(value, str):
        return value
    env = environ if environ is not None else os.environ

    def repl(match: "re.Match") -> str:
        name = match.group(1) or match.group(3)
        default = match.group(2)
        return env.get(name, default if default is not None else match.group(0))

    return _VAR.sub(repl, value)


def load_mcp_config(path: str) -> Dict[str, Dict[str, Any]]:
    """Return the server entries in an mcp.json, whatever key wraps them."""
    if not os.path.exists(path):
        raise McpConfigError(f"mcp config not found: {path}")
    with open(path, "r", encoding="utf-8") as fh:
        try:
            raw = json.load(fh)
        except json.JSONDecodeError as exc:
            raise McpConfigError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise McpConfigError(f"{path} must contain a JSON object")

    for key in SERVER_CONTAINERS:
        servers = raw.get(key)
        if isinstance(servers, dict):
            return servers
    # A file that is itself a single server entry.
    if any(k in raw for k in ("command", "url", "env")):
        return {"default": raw}
    raise McpConfigError(
        f"{path} has no server map; expected one of {SERVER_CONTAINERS}"
    )


def pick_server(
    servers: Dict[str, Dict[str, Any]], name: Optional[str] = None
) -> Tuple[str, Dict[str, Any]]:
    """Choose which MCP server entry describes OpenMetadata."""
    if name:
        if name not in servers:
            raise McpConfigError(
                f"server {name!r} not in mcp config; available: {sorted(servers)}"
            )
        return name, servers[name]

    scored: List[Tuple[int, str]] = []
    for key, entry in servers.items():
        if not isinstance(entry, dict):
            continue
        blob = " ".join(
            [key, str(entry.get("command") or ""), " ".join(map(str, entry.get("args") or [])),
             str(entry.get("url") or ""), " ".join(entry.get("env") or {})]
        ).lower()
        score = 0
        if "openmetadata" in blob:
            score += 10
        if "metadata" in blob:
            score += 3
        if any(k.upper() in {e.upper() for e in (entry.get("env") or {})} for k in HOST_ENV_KEYS):
            score += 5
        if score:
            scored.append((score, key))
    if scored:
        scored.sort(reverse=True)
        best = scored[0][1]
        return best, servers[best]

    usable = [k for k, v in servers.items() if isinstance(v, dict)]
    if len(usable) == 1:
        return usable[0], servers[usable[0]]
    raise McpConfigError(
        "could not tell which MCP server is OpenMetadata; pass --mcp-server NAME. "
        f"Available: {sorted(servers)}"
    )


def connection_from_entry(name: str, entry: Dict[str, Any]) -> OpenMetadataConnection:
    """Turn one MCP server entry into REST connection details."""
    env = {str(k): str(expand(v)) for k, v in (entry.get("env") or {}).items()}
    headers = {str(k): str(expand(v)) for k, v in (entry.get("headers") or {}).items()}
    url = expand(entry.get("url")) if entry.get("url") else None

    upper_env = {k.upper(): v for k, v in env.items()}
    host = next((upper_env[k] for k in HOST_ENV_KEYS if upper_env.get(k)), "")
    token = next((upper_env[k] for k in TOKEN_ENV_KEYS if upper_env.get(k)), None)

    if not host and url:
        host = _host_from_mcp_url(url)
    if not token:
        token = _token_from_headers(headers)
    if not token:
        token = next((os.environ[k] for k in TOKEN_ENV_KEYS if os.environ.get(k)), None)
    if not host:
        host = next((os.environ[k] for k in HOST_ENV_KEYS if os.environ.get(k)), "")

    if not host:
        raise McpConfigError(
            f"MCP server {name!r} does not say where OpenMetadata is. Set one of "
            f"{HOST_ENV_KEYS} in its env, give it a url, or pass --host."
        )

    transport = str(entry.get("type") or ("http" if url else "stdio")).lower()
    verify = str(upper_env.get("OPENMETADATA_VERIFY_SSL", "true")).lower() not in (
        "false", "0", "no",
    )
    return OpenMetadataConnection(
        host_port=host,
        token=token,
        server_name=name,
        transport=transport,
        url=url,
        command=expand(entry.get("command")) if entry.get("command") else None,
        args=[str(expand(a)) for a in (entry.get("args") or [])],
        env=env,
        headers=headers,
        verify_ssl=verify,
    )


def connection_from_file(
    path: str, server: Optional[str] = None
) -> OpenMetadataConnection:
    servers = load_mcp_config(path)
    name, entry = pick_server(servers, server)
    return connection_from_entry(name, entry)


def _host_from_mcp_url(url: str) -> str:
    """``http://om:8585/mcp`` describes a server rooted at ``http://om:8585``."""
    trimmed = url.rstrip("/")
    for suffix in ("/mcp/sse", "/mcp", "/sse", "/api/v1", "/api"):
        if trimmed.endswith(suffix):
            return trimmed[: -len(suffix)] or trimmed
    return trimmed


def _token_from_headers(headers: Dict[str, str]) -> Optional[str]:
    for key, value in headers.items():
        if key.lower() == "authorization" and value:
            return value.split(None, 1)[1] if value.lower().startswith("bearer ") else value
        if key.lower() in ("x-auth-token", "x-api-token") and value:
            return value
    return None


def _mask(token: Optional[str]) -> str:
    if not token:
        return "(none)"
    return f"{token[:6]}…{token[-4:]} ({len(token)} chars)" if len(token) > 14 else "(set)"
