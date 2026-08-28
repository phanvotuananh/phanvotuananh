"""Common shapes for anything that can produce ``ColumnRecord`` objects."""

from __future__ import annotations

from typing import Any, Dict, Iterable, Iterator, List, Optional

from ..models import ColumnRecord
from ..normalize import split_fqn


class SourceError(RuntimeError):
    """Raised when a source cannot be read or understood."""


class Source:
    """Base class. A source is just an iterable of column occurrences."""

    name = "source"

    def records(self) -> Iterator[ColumnRecord]:  # pragma: no cover - interface
        raise NotImplementedError

    def __iter__(self) -> Iterator[ColumnRecord]:
        return self.records()


# --------------------------------------------------------------------------
# Shared parsing of an OpenMetadata table entity, used by every source.
# --------------------------------------------------------------------------

_NAME_KEYS = ("name", "columnName", "column_name")
_DESC_KEYS = ("description", "columnDescription", "column_description", "comment")


def _ref_name(entity: Dict[str, Any], key: str) -> str:
    value = entity.get(key)
    if isinstance(value, dict):
        return str(value.get("name") or value.get("fullyQualifiedName") or "")
    if isinstance(value, str):
        return value
    return ""


def table_context(entity: Dict[str, Any]) -> Dict[str, str]:
    """Pull service / database / schema / table out of a table entity.

    Explicit relationship fields win; anything missing is recovered from the
    fully-qualified name, which OpenMetadata always sets.
    """
    fqn = str(entity.get("fullyQualifiedName") or entity.get("fqn") or "")
    parts = split_fqn(fqn) if fqn else []

    service = _ref_name(entity, "service") or (parts[0] if len(parts) > 0 else "")
    database = _ref_name(entity, "database") or (parts[1] if len(parts) > 1 else "")
    schema = (
        _ref_name(entity, "databaseSchema")
        or _ref_name(entity, "schema")
        or (parts[2] if len(parts) > 2 else "")
    )
    name = str(entity.get("name") or "") or (parts[-1] if parts else "")

    if not fqn:
        fqn = ".".join(p for p in (service, database, schema, name) if p)
    return {
        "table_fqn": fqn,
        "service": service,
        "database": database,
        "db_schema": schema,
        "table_name": name,
    }


def _first(entity: Dict[str, Any], keys: Iterable[str]) -> str:
    for key in keys:
        value = entity.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def iter_columns(
    columns: Optional[List[Dict[str, Any]]],
    ctx: Dict[str, str],
    prefix: str = "",
) -> Iterator[ColumnRecord]:
    """Flatten a column list, recursing into struct children."""
    if not columns:
        return
    for col in columns:
        if not isinstance(col, dict):
            continue
        name = _first(col, _NAME_KEYS)
        if not name:
            continue
        path = f"{prefix}{name}"
        yield ColumnRecord(
            column_name=name,
            column_path=path,
            description=_first(col, _DESC_KEYS),
            table_fqn=ctx["table_fqn"],
            service=ctx["service"],
            database=ctx["database"],
            db_schema=ctx["db_schema"],
            table_name=ctx["table_name"],
            data_type=str(col.get("dataTypeDisplay") or col.get("dataType") or ""),
        )
        children = col.get("children")
        if children:
            yield from iter_columns(children, ctx, prefix=f"{path}.")


def records_from_table(entity: Dict[str, Any]) -> Iterator[ColumnRecord]:
    """Every column of one OpenMetadata table entity."""
    ctx = table_context(entity)
    yield from iter_columns(entity.get("columns"), ctx)
