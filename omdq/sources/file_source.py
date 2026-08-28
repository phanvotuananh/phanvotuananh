"""Read an OpenMetadata export off disk.

Exports come in more than one shape, so the reader sniffs rather than
demands a format:

* a JSON array of table entities
* a REST-style envelope, ``{"data": [...], "paging": {...}}``
* JSON Lines, one table entity (or one column row) per line
* CSV/TSV, either one row per column or OpenMetadata's ``column.*`` layout

Large files are streamed. A multi-gigabyte array or JSONL file never lands
in memory whole; only one entity at a time does.
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import os
import re
from typing import Any, Dict, Iterator, Optional, Sequence, TextIO

from ..models import ColumnRecord
from ..normalize import split_fqn
from .base import Source, SourceError, records_from_table

CHUNK = 1 << 20  # 1 MiB reads

# Keys that hold the entity list inside a REST-style envelope.
ENVELOPE_KEYS = ("data", "entities", "tables", "results", "hits", "items")
_ENVELOPE_ARRAY = re.compile(
    r'"(?:%s)"\s*:\s*\[' % "|".join(ENVELOPE_KEYS)
)

# Header aliases for flat, one-row-per-column files.
COLUMN_NAME_HEADERS = (
    "column.name", "column_name", "columnname", "column", "col_name", "colname",
    "field_name", "field", "name",
)
COLUMN_DESC_HEADERS = (
    "column.description", "column_description", "columndescription",
    "description", "desc", "comment", "column.displayname", "mo_ta", "dien_giai",
)
COLUMN_FQN_HEADERS = (
    "column.fullyqualifiedname", "column_fqn", "columnfqn", "column.fqn",
)
TABLE_HEADERS = (
    "table.fullyqualifiedname", "table_fqn", "tablefqn", "table.fqn",
    "fullyqualifiedname", "table_name", "tablename", "table", "entity_fqn",
    "entityfqn", "parent",
)
TYPE_HEADERS = (
    "column.datatypedisplay", "column.datatype", "datatypedisplay", "datatype",
    "data_type", "type",
)


class FileSource(Source):
    """Column records read from one exported file."""

    def __init__(
        self,
        path: str,
        table_fqn: Optional[str] = None,
        field_map: Optional[Dict[str, str]] = None,
        encoding: str = "utf-8",
    ) -> None:
        self.path = path
        self.name = f"file:{os.path.basename(path)}"
        self.default_table_fqn = table_fqn or ""
        self.field_map = {k: v for k, v in (field_map or {}).items() if v}
        self.encoding = encoding
        if not os.path.exists(path):
            raise SourceError(f"file not found: {path}")

    # ------------------------------------------------------------------ open

    def _open(self) -> TextIO:
        if self.path.endswith(".gz"):
            return io.TextIOWrapper(
                gzip.open(self.path, "rb"), encoding=self.encoding, errors="replace"
            )
        return open(self.path, "r", encoding=self.encoding, errors="replace", newline="")

    def _sniff(self) -> str:
        ext = os.path.splitext(self.path[:-3] if self.path.endswith(".gz") else self.path)[1].lower()
        if ext in (".csv", ".tsv", ".txt"):
            return "csv"
        if ext in (".jsonl", ".ndjson"):
            return "jsonl"
        if ext == ".json":
            return "json"
        with self._open() as fh:
            head = fh.read(4096).lstrip()
        if head[:1] in ("[", "{"):
            return "json"
        return "csv"

    # -------------------------------------------------------------- iterate

    def records(self) -> Iterator[ColumnRecord]:
        kind = self._sniff()
        if kind == "csv":
            yield from self._csv_records()
        else:
            yield from self._json_records(jsonl=kind == "jsonl")

    # ---------------------------------------------------------------- JSON

    def _json_records(self, jsonl: bool = False) -> Iterator[ColumnRecord]:
        with self._open() as fh:
            for value in stream_json_values(fh, jsonl=jsonl):
                yield from records_from_any(value, self.default_table_fqn)

    # ----------------------------------------------------------------- CSV

    def _csv_records(self) -> Iterator[ColumnRecord]:
        with self._open() as fh:
            sample = fh.read(8192)
            fh.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
            except csv.Error:
                dialect = csv.excel
            reader = csv.DictReader(fh, dialect=dialect)
            if not reader.fieldnames:
                raise SourceError(f"no header row in {self.path}")
            mapping = self._resolve_headers(reader.fieldnames)
            for row in reader:
                record = self._record_from_row(row, mapping)
                if record is not None:
                    yield record

    def _resolve_headers(self, fieldnames: Sequence[str]) -> Dict[str, Optional[str]]:
        lookup = {(f or "").strip().lower().lstrip("﻿").rstrip("*"): f for f in fieldnames}

        def pick(kind: str, candidates: Sequence[str]) -> Optional[str]:
            override = self.field_map.get(kind)
            if override:
                if override not in fieldnames:
                    raise SourceError(
                        f"--map {kind}={override} not among headers: {list(fieldnames)}"
                    )
                return override
            for cand in candidates:
                if cand in lookup:
                    return lookup[cand]
            return None

        mapping = {
            "column": pick("column", COLUMN_NAME_HEADERS),
            "description": pick("description", COLUMN_DESC_HEADERS),
            "column_fqn": pick("column_fqn", COLUMN_FQN_HEADERS),
            "table": pick("table", TABLE_HEADERS),
            "data_type": pick("data_type", TYPE_HEADERS),
        }
        if not mapping["column"] and not mapping["column_fqn"]:
            raise SourceError(
                f"could not find a column-name header in {self.path}. "
                f"Headers were {list(fieldnames)}. Use --map column=<header>."
            )
        if not mapping["description"]:
            raise SourceError(
                f"could not find a description header in {self.path}. "
                f"Headers were {list(fieldnames)}. Use --map description=<header>."
            )
        return mapping

    def _record_from_row(
        self, row: Dict[str, str], mapping: Dict[str, Optional[str]]
    ) -> Optional[ColumnRecord]:
        col_fqn = (row.get(mapping["column_fqn"]) or "").strip() if mapping["column_fqn"] else ""
        name = (row.get(mapping["column"]) or "").strip() if mapping["column"] else ""
        table_fqn = (row.get(mapping["table"]) or "").strip() if mapping["table"] else ""

        if col_fqn:
            parts = split_fqn(col_fqn)
            if not name and parts:
                name = parts[-1]
            if not table_fqn and len(parts) > 1:
                table_fqn = ".".join(parts[:-1])
        if not name:
            return None
        table_fqn = table_fqn or self.default_table_fqn
        parts = split_fqn(table_fqn) if table_fqn else []
        return ColumnRecord(
            column_name=name,
            column_path=name,
            description=(row.get(mapping["description"]) or "") if mapping["description"] else "",
            table_fqn=table_fqn,
            service=parts[0] if len(parts) > 0 else "",
            database=parts[1] if len(parts) > 1 else "",
            db_schema=parts[2] if len(parts) > 2 else "",
            table_name=parts[-1] if parts else "",
            data_type=(row.get(mapping["data_type"]) or "") if mapping["data_type"] else "",
        )


# --------------------------------------------------------------------------
# Shape-agnostic JSON handling
# --------------------------------------------------------------------------


def records_from_any(value: Any, default_table_fqn: str = "") -> Iterator[ColumnRecord]:
    """Turn whatever a JSON document yielded into column records."""
    if isinstance(value, list):
        for item in value:
            yield from records_from_any(item, default_table_fqn)
        return
    if not isinstance(value, dict):
        return

    for key in ENVELOPE_KEYS:
        inner = value.get(key)
        if isinstance(inner, list):
            yield from records_from_any(inner, default_table_fqn)
            return
        # Elasticsearch nests the real list one level down: {"hits": {"hits": []}}.
        if isinstance(inner, dict) and any(
            isinstance(inner.get(k), list) for k in ENVELOPE_KEYS
        ):
            yield from records_from_any(inner, default_table_fqn)
            return

    if isinstance(value.get("columns"), list):
        yield from records_from_table(value)
        return

    # Elasticsearch-style hit wrapper.
    if isinstance(value.get("_source"), dict):
        yield from records_from_any(value["_source"], default_table_fqn)
        return

    # A flat, one-column-per-object row.
    record = _flat_record(value, default_table_fqn)
    if record is not None:
        yield record


def _flat_record(obj: Dict[str, Any], default_table_fqn: str) -> Optional[ColumnRecord]:
    lower = {str(k).strip().lower().rstrip("*"): v for k, v in obj.items()}

    def get(candidates: Sequence[str]) -> str:
        for cand in candidates:
            value = lower.get(cand)
            if isinstance(value, str) and value.strip():
                return value
        return ""

    col_fqn = get(COLUMN_FQN_HEADERS)
    name = get(COLUMN_NAME_HEADERS)
    table_fqn = get(TABLE_HEADERS)
    if col_fqn:
        parts = split_fqn(col_fqn)
        name = name or (parts[-1] if parts else "")
        if not table_fqn and len(parts) > 1:
            table_fqn = ".".join(parts[:-1])
    if not name:
        return None
    # Without any description-ish key this object is not a column row at all.
    if not any(key in lower for key in COLUMN_DESC_HEADERS):
        return None
    table_fqn = table_fqn or default_table_fqn
    parts = split_fqn(table_fqn) if table_fqn else []
    return ColumnRecord(
        column_name=name,
        column_path=name,
        description=get(COLUMN_DESC_HEADERS),
        table_fqn=table_fqn,
        service=parts[0] if len(parts) > 0 else "",
        database=parts[1] if len(parts) > 1 else "",
        db_schema=parts[2] if len(parts) > 2 else "",
        table_name=parts[-1] if parts else "",
        data_type=get(TYPE_HEADERS),
    )


def stream_json_values(fh: TextIO, jsonl: bool = False) -> Iterator[Any]:
    """Yield JSON values from a stream without loading the whole file.

    Handles a top-level array, JSON Lines, a bare object, and a REST envelope
    whose entity array is streamed in place rather than buffered.
    """
    decoder = json.JSONDecoder()
    buf = fh.read(CHUNK)
    if not buf.strip():
        return

    start = _skip_ws(buf, 0)
    if buf[start] == "{" and not jsonl:
        # An envelope hides its entity list behind a key. Find that list and
        # stream it; if there is no such key, fall through and decode the
        # top-level values one at a time, which covers both JSON Lines and a
        # single table entity.
        buf, found = _find_envelope_array(fh, buf, start)
        if found is not None:
            start = found

    yield from _stream_values(decoder, fh, buf, start)


def _skip_ws(buf: str, i: int) -> int:
    while i < len(buf) and buf[i] in " \t\r\n":
        i += 1
    return i


def _find_envelope_array(fh: TextIO, buf: str, start: int):
    """Locate ``"data": [`` (or a sibling key) near the top of an envelope.

    Returns ``(buffer, index_of_the_bracket)``, or ``(buffer, None)`` when the
    document is not a recognisable envelope. The buffer comes back either way,
    because the search may have pulled more of the stream into it and that
    data must not be dropped.
    """
    # The envelope keys sit at the head of the document in every OpenMetadata
    # response, so a bounded look-ahead is enough and keeps this cheap.
    while True:
        match = _ENVELOPE_ARRAY.search(buf, start)
        if match is not None:
            # Point at the '[' itself; the streamer needs to see it to know
            # it is walking an array rather than concatenated values.
            return buf, match.end() - 1
        if len(buf) >= 4 * CHUNK:
            return buf, None
        chunk = fh.read(CHUNK)
        if not chunk:
            return buf, None
        buf += chunk


def _stream_values(
    decoder: json.JSONDecoder, fh: TextIO, buf: str, idx: int
) -> Iterator[Any]:
    """Decode values one at a time, refilling the buffer as needed."""
    in_array = False
    if idx < len(buf) and buf[idx] == "[":
        in_array = True
        idx += 1

    while True:
        idx = _skip_ws(buf, idx)
        while idx < len(buf) and buf[idx] in ",;":
            idx += 1
            idx = _skip_ws(buf, idx)
        if idx >= len(buf):
            chunk = fh.read(CHUNK)
            if not chunk:
                return
            buf, idx = buf[idx:] + chunk, 0
            continue
        if buf[idx] == "]":
            if in_array:
                return
            idx += 1
            continue

        while True:
            try:
                value, end = decoder.raw_decode(buf, idx)
                break
            except ValueError:
                chunk = fh.read(CHUNK)
                if not chunk:
                    remainder = buf[idx:].strip()
                    if remainder and remainder not in ("]", "}"):
                        raise SourceError(
                            "truncated or malformed JSON near: "
                            + remainder[:120].replace("\n", " ")
                        )
                    return
                buf += chunk
        yield value
        idx = end
        if idx > CHUNK:
            buf, idx = buf[idx:], 0
