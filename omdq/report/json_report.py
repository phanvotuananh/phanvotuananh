"""Full machine-readable report, written incrementally."""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, Optional, TextIO

from ..config import Config
from ..models import Summary


def summary_dict(summary: Summary, config: Config) -> Dict[str, Any]:
    return {
        "columns_scanned": summary.columns_scanned,
        "tables_scanned": summary.tables_scanned,
        "column_names": summary.groups,
        "violations": summary.violations,
        "by_status": summary.by_status,
        "scope": summary.scope,
        "duration_seconds": summary.duration_seconds,
        "sources": summary.sources,
        "config": config.to_dict(),
    }


def write_json(
    path_or_stream,
    store,
    summary: Summary,
    config: Config,
    statuses: Optional[Iterable[str]] = None,
    limit: Optional[int] = None,
) -> None:
    close = False
    if hasattr(path_or_stream, "write"):
        fh: TextIO = path_or_stream
    else:
        fh = open(path_or_stream, "w", encoding="utf-8")
        close = True
    try:
        fh.write('{\n  "summary": ')
        json.dump(summary_dict(summary, config), fh, ensure_ascii=False, indent=2)
        fh.write(',\n  "groups": [\n')
        first = True
        for group in store.iter_groups(statuses=statuses, limit=limit):
            if not first:
                fh.write(",\n")
            first = False
            fh.write("    ")
            json.dump(group, fh, ensure_ascii=False)
        fh.write("\n  ]\n}\n")
    finally:
        if close:
            fh.close()
