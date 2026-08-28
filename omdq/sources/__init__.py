"""Where column metadata comes from: exported files, the REST API, or MCP."""

from .base import Source, SourceError

__all__ = ["Source", "SourceError"]
