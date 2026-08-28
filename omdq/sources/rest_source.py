"""Scan a live OpenMetadata server over its REST API.

The table list endpoint returns columns inline when asked for them, so one
cursor-paged sweep is enough to see every column in the catalogue. Pages are
fetched sequentially (the cursor forces that) but each page is handed
straight to the analyser, so a scan of a large catalogue never holds more
than one page in memory.
"""

from __future__ import annotations

import time
from typing import Any, Dict, Iterator, List, Optional
from urllib.parse import urljoin

from ..models import ColumnRecord
from .base import Source, SourceError, records_from_table

DEFAULT_FIELDS = "columns"
DEFAULT_PAGE_SIZE = 500
MAX_PAGE_SIZE = 1000


class RestSource(Source):
    """Column records pulled from ``/api/v1/tables``."""

    def __init__(
        self,
        host_port: str,
        token: Optional[str] = None,
        page_size: int = DEFAULT_PAGE_SIZE,
        service: Optional[str] = None,
        database: Optional[str] = None,
        db_schema: Optional[str] = None,
        include_deleted: bool = False,
        timeout: float = 60.0,
        max_retries: int = 4,
        verify_ssl: bool = True,
        max_tables: Optional[int] = None,
        progress: Optional[callable] = None,
    ) -> None:
        self.base_url = _normalize_base(host_port)
        self.name = f"rest:{self.base_url}"
        self.token = token
        self.page_size = max(1, min(int(page_size), MAX_PAGE_SIZE))
        self.service = service
        self.database = database
        self.db_schema = db_schema
        self.include_deleted = include_deleted
        self.timeout = timeout
        self.max_retries = max_retries
        self.verify_ssl = verify_ssl
        self.max_tables = max_tables
        self.progress = progress
        self.tables_seen = 0

        try:
            import requests
        except ImportError as exc:  # pragma: no cover
            raise SourceError("the 'requests' package is required for REST scans") from exc
        self._session = requests.Session()
        headers = {"Accept": "application/json", "User-Agent": "omdq/0.1"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._session.headers.update(headers)

    # ------------------------------------------------------------------ http

    def _get(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        url = urljoin(self.base_url + "/", path.lstrip("/"))
        last_error: Optional[Exception] = None
        for attempt in range(self.max_retries):
            try:
                resp = self._session.get(
                    url, params=params, timeout=self.timeout, verify=self.verify_ssl
                )
                if resp.status_code in (429, 500, 502, 503, 504):
                    raise TransientError(f"HTTP {resp.status_code} from {url}")
                if resp.status_code == 401:
                    raise SourceError(
                        "OpenMetadata rejected the token (HTTP 401). Check "
                        "OPENMETADATA_JWT_TOKEN or --token."
                    )
                if resp.status_code == 403:
                    raise SourceError(
                        f"Not authorised to read {url} (HTTP 403). The bot user "
                        "needs ViewAll on tables."
                    )
                resp.raise_for_status()
                return resp.json()
            except SourceError:
                raise
            except Exception as exc:  # transient network/HTTP problem
                last_error = exc
                if attempt == self.max_retries - 1:
                    break
                time.sleep(2 ** attempt)
        raise SourceError(f"GET {url} failed after {self.max_retries} attempts: {last_error}")

    # ------------------------------------------------------------- iteration

    def check(self) -> Dict[str, Any]:
        """Verify connectivity and credentials before a long scan."""
        version = self._get("/api/v1/system/version", {})
        page = self._get("/api/v1/tables", {"limit": 1, "fields": DEFAULT_FIELDS})
        total = (page.get("paging") or {}).get("total")
        return {"version": version.get("version", "unknown"), "tables": total}

    def records(self) -> Iterator[ColumnRecord]:
        after: Optional[str] = None
        while True:
            params: Dict[str, Any] = {
                "limit": self.page_size,
                "fields": DEFAULT_FIELDS,
                "include": "all" if self.include_deleted else "non-deleted",
            }
            if after:
                params["after"] = after
            if self.service:
                params["service"] = self.service
            if self.database:
                params["database"] = self.database
            if self.db_schema:
                params["databaseSchema"] = self.db_schema

            page = self._get("/api/v1/tables", params)
            entities: List[Dict[str, Any]] = page.get("data") or []
            if not entities:
                return
            for entity in entities:
                yield from records_from_table(entity)
            self.tables_seen += len(entities)
            if self.progress:
                self.progress(self.tables_seen)
            if self.max_tables and self.tables_seen >= self.max_tables:
                return
            after = (page.get("paging") or {}).get("after")
            if not after:
                return


class TransientError(RuntimeError):
    """Retryable HTTP condition."""


def _normalize_base(host_port: str) -> str:
    """Accept ``host:8585``, a full URL, or one that already ends in /api."""
    url = (host_port or "").strip().rstrip("/")
    if not url:
        raise SourceError("OpenMetadata host is empty")
    if "://" not in url:
        url = "http://" + url
    for suffix in ("/api/v1", "/api"):
        if url.endswith(suffix):
            url = url[: -len(suffix)]
    return url
