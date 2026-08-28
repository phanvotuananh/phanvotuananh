"""Disk-backed staging for a scan.

Everything ingested lands in SQLite rather than a Python dict, which is what
lets a scan cover millions of columns on an ordinary laptop. Analysis reads
the table back in column-name order and aggregates one name group at a time,
so peak memory tracks the number of *distinct descriptions* for a single
column name, never the number of rows.
"""

from __future__ import annotations

import json
import os
import sqlite3
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

from .models import ColumnRecord

SCHEMA = """
CREATE TABLE IF NOT EXISTS columns (
    scope_key   TEXT NOT NULL,
    name_key    TEXT NOT NULL,
    column_name TEXT NOT NULL,
    desc_key    TEXT NOT NULL,
    description TEXT NOT NULL,
    table_fqn   TEXT NOT NULL,
    column_path TEXT NOT NULL,
    data_type   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS groups (
    scope_key   TEXT NOT NULL,
    name_key    TEXT NOT NULL,
    column_name TEXT NOT NULL,
    status      TEXT NOT NULL,
    occurrences INTEGER NOT NULL,
    distinct_descriptions INTEGER NOT NULL,
    missing_count INTEGER NOT NULL,
    canonical   TEXT,
    canonical_source TEXT NOT NULL DEFAULT 'none',
    min_similarity REAL,
    max_similarity REAL,
    variants_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

# Bulk-load settings. Durability does not matter: this database is a scratch
# file rebuilt from the source on every scan.
#
# temp_store stays FILE on purpose. The analysis pass reads the whole table in
# column-name order, and SQLite sorts to satisfy that; with temp_store=MEMORY
# the sorter holds the run in RAM, which on a six-million-column scan is the
# single largest allocation in the process. Spilling it to disk keeps peak
# memory flat no matter how large the catalogue is.
BULK_PRAGMAS = (
    "PRAGMA journal_mode = OFF",
    "PRAGMA synchronous = OFF",
    "PRAGMA temp_store = FILE",
)

_INSERT = (
    "INSERT INTO columns (scope_key, name_key, column_name, desc_key, "
    "description, table_fqn, column_path, data_type) VALUES (?,?,?,?,?,?,?,?)"
)


class ColumnStore:
    """Write-then-scan staging table for column occurrences."""

    def __init__(
        self,
        path: Optional[str] = None,
        batch_size: int = 20_000,
        cache_mb: int = 128,
    ) -> None:
        self.path = path or ":memory:"
        self.batch_size = batch_size
        self.cache_mb = max(8, int(cache_mb))
        self._buffer: List[Tuple[str, ...]] = []
        self._count = 0
        # Running estimate during ingest, replaced by an exact count at the end.
        # Holding every table name in a set would cost hundreds of megabytes on
        # a large catalogue, so the exact figure comes from SQL instead.
        self._table_count = 0
        self._last_table: Optional[str] = None

        if path and path != ":memory:" and os.path.exists(path):
            os.remove(path)
        self.conn = sqlite3.connect(self.path)
        self.conn.execute("PRAGMA page_size = 8192")
        for pragma in BULK_PRAGMAS:
            self.conn.execute(pragma)
        self.conn.execute(f"PRAGMA cache_size = -{self.cache_mb * 1024}")
        self.conn.executescript(SCHEMA)

    # ------------------------------------------------------------- ingestion

    def add(
        self,
        record: ColumnRecord,
        scope_key: str,
        name_key: str,
        desc_key: str,
    ) -> None:
        self._buffer.append(
            (
                scope_key,
                name_key,
                record.column_name,
                desc_key,
                record.description or "",
                record.table_fqn,
                record.column_path,
                record.data_type or "",
            )
        )
        self._count += 1
        if record.table_fqn != self._last_table:
            self._table_count += 1
            self._last_table = record.table_fqn
        if len(self._buffer) >= self.batch_size:
            self.flush()

    def flush(self) -> None:
        if not self._buffer:
            return
        self.conn.executemany(_INSERT, self._buffer)
        self._buffer.clear()

    def finish_ingest(self) -> None:
        """Close out the load and build the index the analysis pass reads."""
        self.flush()
        self.conn.commit()
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_columns_group "
            "ON columns (scope_key, name_key)"
        )
        self.conn.commit()
        self.conn.execute("ANALYZE")
        # Exact, and cheap: the ephemeral index SQLite builds for this holds one
        # entry per table, not per column.
        self._table_count = int(
            self.conn.execute("SELECT COUNT(DISTINCT table_fqn) FROM columns").fetchone()[0]
        )

    @property
    def column_count(self) -> int:
        return self._count

    @property
    def table_count(self) -> int:
        """Distinct tables seen. Exact once :meth:`finish_ingest` has run."""
        return self._table_count

    # -------------------------------------------------------------- analysis

    def iter_name_groups(self) -> Iterator[Tuple[str, str, str, Iterator[Tuple]]]:
        """Yield ``(scope_key, name_key, column_name, rows)`` per column name.

        ``rows`` must be consumed before advancing to the next group; it is a
        view onto one forward-only cursor, not a materialised list.
        """
        cur = self.conn.cursor()
        cur.arraysize = 5_000
        cur.execute(
            "SELECT scope_key, name_key, column_name, desc_key, description, "
            "table_fqn FROM columns ORDER BY scope_key, name_key"
        )
        current: Optional[Tuple[str, str]] = None
        pending: Optional[Tuple] = None

        def take(scope: str, name: str) -> Iterator[Tuple]:
            nonlocal pending
            while True:
                row = pending or cur.fetchone()
                pending = None
                if row is None:
                    return
                if (row[0], row[1]) != (scope, name):
                    pending = row
                    return
                yield row

        while True:
            row = pending or cur.fetchone()
            if row is None:
                return
            pending = row
            current = (row[0], row[1])
            yield row[0], row[1], row[2], take(row[0], row[1])
            # Drain anything the consumer left behind so the cursor advances.
            while True:
                nxt = pending or cur.fetchone()
                pending = None
                if nxt is None:
                    return
                if (nxt[0], nxt[1]) != current:
                    pending = nxt
                    break

    def iter_occurrences(self, name_key: str, scope_key: str = "") -> Iterator[Tuple]:
        cur = self.conn.execute(
            "SELECT table_fqn, column_path, description, data_type FROM columns "
            "WHERE scope_key = ? AND name_key = ? ORDER BY table_fqn",
            (scope_key, name_key),
        )
        while True:
            rows = cur.fetchmany(1_000)
            if not rows:
                return
            for row in rows:
                yield row

    # ---------------------------------------------------------------- groups

    def save_groups(self, rows: Iterable[Tuple]) -> None:
        self.conn.executemany(
            "INSERT INTO groups (scope_key, name_key, column_name, status, "
            "occurrences, distinct_descriptions, missing_count, canonical, "
            "canonical_source, min_similarity, max_similarity, variants_json) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            rows,
        )
        self.conn.commit()

    def index_groups(self) -> None:
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_groups_status ON groups (status)"
        )
        self.conn.commit()

    def iter_groups(
        self,
        statuses: Optional[Iterable[str]] = None,
        order: str = "severity",
        limit: Optional[int] = None,
    ) -> Iterator[Dict[str, Any]]:
        sql = (
            "SELECT scope_key, name_key, column_name, status, occurrences, "
            "distinct_descriptions, missing_count, canonical, canonical_source, "
            "min_similarity, max_similarity, variants_json FROM groups"
        )
        params: List[Any] = []
        statuses = list(statuses) if statuses is not None else None
        if statuses:
            sql += " WHERE status IN (%s)" % ",".join("?" * len(statuses))
            params.extend(statuses)
        if order == "severity":
            sql += " ORDER BY distinct_descriptions DESC, occurrences DESC, name_key"
        elif order == "name":
            sql += " ORDER BY scope_key, name_key"
        if limit:
            sql += " LIMIT %d" % int(limit)

        cur = self.conn.execute(sql, params)
        cur.arraysize = 500
        while True:
            rows = cur.fetchmany(500)
            if not rows:
                return
            for row in rows:
                yield {
                    "scope_key": row[0],
                    "name_key": row[1],
                    "column_name": row[2],
                    "status": row[3],
                    "occurrences": row[4],
                    "distinct_descriptions": row[5],
                    "missing_count": row[6],
                    "canonical": row[7],
                    "canonical_source": row[8],
                    "min_similarity": row[9],
                    "max_similarity": row[10],
                    "variants": json.loads(row[11]),
                }

    def count_groups(self, statuses: Optional[Iterable[str]] = None) -> int:
        sql = "SELECT COUNT(*) FROM groups"
        params: List[Any] = []
        statuses = list(statuses) if statuses is not None else None
        if statuses:
            sql += " WHERE status IN (%s)" % ",".join("?" * len(statuses))
            params.extend(statuses)
        return int(self.conn.execute(sql, params).fetchone()[0])

    # ------------------------------------------------------------------ misc

    def set_meta(self, key: str, value: Any) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            (key, json.dumps(value)),
        )
        self.conn.commit()

    def get_meta(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute(
            "SELECT value FROM meta WHERE key = ?", (key,)
        ).fetchone()
        return json.loads(row[0]) if row else default

    def close(self) -> None:
        try:
            self.conn.close()
        except sqlite3.Error:
            pass

    def __enter__(self) -> "ColumnStore":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
