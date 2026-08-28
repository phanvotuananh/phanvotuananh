"""Data carriers shared by ingestion, analysis and reporting."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence


@dataclass(frozen=True)
class ColumnRecord:
    """One column occurrence, flattened out of whatever source produced it.

    Nested columns (structs) keep their dotted path in ``column_path`` while
    ``column_name`` stays the leaf, because the rule is about the leaf name.
    """

    __slots__ = (
        "column_name",
        "column_path",
        "description",
        "table_fqn",
        "service",
        "database",
        "db_schema",
        "table_name",
        "data_type",
    )

    column_name: str
    column_path: str
    description: str
    table_fqn: str
    service: str
    database: str
    db_schema: str
    table_name: str
    data_type: str

    @property
    def column_fqn(self) -> str:
        if self.table_fqn:
            return f"{self.table_fqn}.{self.column_path}"
        return self.column_path


@dataclass
class Variant:
    """One distinct description observed for a column name."""

    desc_key: str
    description: str
    count: int
    sample_tables: List[str] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return self.desc_key == ""


@dataclass
class ColumnGroup:
    """Every occurrence of a single column name inside one scope."""

    name_key: str
    column_name: str
    scope_key: str
    variants: List[Variant]
    status: str = "ok"
    canonical: Optional[str] = None
    canonical_source: str = "none"
    max_similarity: Optional[float] = None
    min_similarity: Optional[float] = None

    @property
    def occurrences(self) -> int:
        return sum(v.count for v in self.variants)

    @property
    def described_variants(self) -> List[Variant]:
        return [v for v in self.variants if not v.is_empty]

    @property
    def distinct_descriptions(self) -> int:
        return len(self.described_variants)

    @property
    def missing_count(self) -> int:
        return sum(v.count for v in self.variants if v.is_empty)

    @property
    def tables(self) -> List[str]:
        seen: List[str] = []
        for v in self.variants:
            for t in v.sample_tables:
                if t not in seen:
                    seen.append(t)
        return seen

    @property
    def is_violation(self) -> bool:
        return self.status not in ("ok", "ignored")


@dataclass
class Summary:
    """Counters for the whole run."""

    columns_scanned: int = 0
    tables_scanned: int = 0
    groups: int = 0
    by_status: Dict[str, int] = field(default_factory=dict)
    scope: str = "global"
    duration_seconds: float = 0.0
    sources: List[str] = field(default_factory=list)

    @property
    def violations(self) -> int:
        return sum(
            n for status, n in self.by_status.items() if status not in ("ok", "ignored")
        )


@dataclass
class Report:
    summary: Summary
    groups: Sequence[ColumnGroup]
