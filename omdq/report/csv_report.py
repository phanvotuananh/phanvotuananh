"""Spreadsheet output: one file to review, one file to act on."""

from __future__ import annotations

import csv
from typing import Iterable, Optional

from ..config import Config
from ..models import Summary
from ..normalize import normalize_description

REVIEW_HEADER = [
    "status",
    "scope",
    "column_name",
    "occurrences",
    "distinct_descriptions",
    "missing_count",
    "min_similarity",
    "suggested_description",
    "suggestion_source",
    "variant_description",
    "variant_count",
    "sample_tables",
]

FIX_HEADER = [
    "status",
    "table_fqn",
    "column_path",
    "column_name",
    "data_type",
    "current_description",
    "suggested_description",
    "suggestion_source",
]


def write_csv(
    path,
    store,
    summary: Summary,
    config: Config,
    statuses: Optional[Iterable[str]] = None,
    limit: Optional[int] = None,
) -> int:
    """One row per distinct description, grouped by column name."""
    rows = 0
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(REVIEW_HEADER)
        for group in store.iter_groups(statuses=statuses, limit=limit):
            for variant in group["variants"]:
                writer.writerow(
                    [
                        group["status"],
                        group["scope_key"],
                        group["column_name"],
                        group["occurrences"],
                        group["distinct_descriptions"],
                        group["missing_count"],
                        group["min_similarity"],
                        group["canonical"] or "",
                        group["canonical_source"],
                        "(no description)" if variant["empty"] else variant["description"],
                        variant["count"],
                        " | ".join(variant["tables"]),
                    ]
                )
                rows += 1
    return rows


def write_fix_csv(
    path,
    store,
    config: Config,
    statuses: Optional[Iterable[str]] = None,
    limit: Optional[int] = None,
) -> int:
    """One row per column occurrence that does not match the suggestion.

    This is the file you hand back to OpenMetadata: every table and column
    whose description needs changing, and what to change it to.
    """
    rows = 0
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(FIX_HEADER)
        for group in store.iter_groups(statuses=statuses, limit=limit):
            canonical = group["canonical"]
            if not canonical:
                continue
            target = normalize_description(canonical, config.desc_match)
            for table_fqn, column_path, description, data_type in store.iter_occurrences(
                group["name_key"], group["scope_key"]
            ):
                if normalize_description(description, config.desc_match) == target:
                    continue
                writer.writerow(
                    [
                        group["status"],
                        table_fqn,
                        column_path,
                        group["column_name"],
                        data_type,
                        description,
                        canonical,
                        group["canonical_source"],
                    ]
                )
                rows += 1
    return rows
