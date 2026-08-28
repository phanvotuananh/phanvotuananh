"""The rule: one column name, one description.

Ingestion normalises each column occurrence into the store. Analysis then
walks the store one column name at a time and gives that name a verdict:

``ok``                every occurrence carries the same description
``missing_some``      one agreed description, but some occurrences are blank
``missing_all``       nobody described this column anywhere
``conflict_wording``  several descriptions that all say roughly the same thing
``conflict_semantic`` several descriptions that genuinely disagree
``glossary_mismatch`` a description departs from the approved glossary wording
``ignored``           filtered out by config, or too rare to judge
"""

from __future__ import annotations

import json
import time
from collections import Counter
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

from .config import (
    STATUS_CONFLICT_SEMANTIC,
    STATUS_CONFLICT_WORDING,
    STATUS_GLOSSARY_MISMATCH,
    STATUS_IGNORED,
    STATUS_MISSING_ALL,
    STATUS_MISSING_SOME,
    STATUS_OK,
    Config,
)
from .models import ColumnGroup, ColumnRecord, Summary, Variant
from .normalize import (
    display_description,
    is_placeholder,
    normalize_description,
    normalize_name,
    placeholder_keys,
)
from .similarity import pairwise_bounds
from .store import ColumnStore

# Guards against a pathological column whose description embeds the table name
# and therefore has one distinct "variant" per occurrence.
MAX_VARIANTS_TRACKED = 200
MAX_RAW_FORMS_PER_VARIANT = 20
MAX_VARIANTS_COMPARED = 30


class Analyzer:
    def __init__(self, config: Config, store: ColumnStore) -> None:
        self.config = config
        self.store = store
        self.skipped_columns = 0
        self.skipped_tables: set = set()
        # Normalised once here rather than per row, which matters at scale.
        self._placeholders = placeholder_keys(config.placeholders)

    # ------------------------------------------------------------- ingestion

    def ingest(
        self,
        records: Iterable[ColumnRecord],
        progress: Optional[callable] = None,
    ) -> int:
        cfg = self.config
        scope_key = cfg.scope_key
        name_match, desc_match = cfg.name_match, cfg.desc_match
        check_placeholders = cfg.treat_placeholder_as_missing
        placeholders = self._placeholders
        add = self.store.add
        added = 0
        for record in records:
            if cfg.is_ignored_table(record.table_fqn, record.service):
                self.skipped_tables.add(record.table_fqn)
                self.skipped_columns += 1
                continue
            if cfg.is_ignored_column(record.column_name):
                self.skipped_columns += 1
                continue

            desc = record.description or ""
            if check_placeholders and is_placeholder(desc, placeholders):
                desc_key = ""
            else:
                desc_key = normalize_description(desc, desc_match)

            add(
                record,
                scope_key=scope_key(record.service, record.database, record.db_schema),
                name_key=normalize_name(record.column_name, name_match),
                desc_key=desc_key,
            )
            added += 1
            if progress and added % 50_000 == 0:
                progress(added)
        self.store.finish_ingest()
        return added

    # -------------------------------------------------------------- analysis

    def analyze(self, progress: Optional[callable] = None) -> Summary:
        started = time.time()
        summary = Summary(scope=self.config.scope)
        summary.columns_scanned = self.store.column_count
        summary.tables_scanned = self.store.table_count
        by_status: Counter = Counter()

        batch: List[Tuple] = []
        n_groups = 0
        for scope_key, name_key, column_name, rows in self.store.iter_name_groups():
            group = self._build_group(scope_key, name_key, column_name, rows)
            self._classify(group)
            by_status[group.status] += 1
            n_groups += 1
            batch.append(_group_row(group))
            if len(batch) >= 5_000:
                self.store.save_groups(batch)
                batch.clear()
            if progress and n_groups % 25_000 == 0:
                progress(n_groups)
        if batch:
            self.store.save_groups(batch)
        self.store.index_groups()

        summary.groups = n_groups
        summary.by_status = dict(by_status)
        summary.duration_seconds = round(time.time() - started, 3)
        return summary

    # ---------------------------------------------------------------- detail

    def _build_group(
        self,
        scope_key: str,
        name_key: str,
        column_name: str,
        rows: Iterator[Tuple],
    ) -> ColumnGroup:
        """Fold one column name's rows into per-description variants.

        Memory here is bounded by the number of distinct descriptions, not by
        the number of tables the column appears in.
        """
        counts: Counter = Counter()
        raw_forms: Dict[str, Counter] = {}
        samples: Dict[str, List[str]] = {}
        display_name = column_name
        max_samples = self.config.max_sample_tables
        truncated = False

        for row in rows:
            _, _, col_name, desc_key, description, table_fqn = row
            if col_name < display_name:
                display_name = col_name
            if desc_key not in counts and len(counts) >= MAX_VARIANTS_TRACKED:
                truncated = True
                continue
            counts[desc_key] += 1
            forms = raw_forms.setdefault(desc_key, Counter())
            if description and (
                description in forms or len(forms) < MAX_RAW_FORMS_PER_VARIANT
            ):
                forms[description] += 1
            bucket = samples.setdefault(desc_key, [])
            if len(bucket) < max_samples:
                bucket.append(table_fqn)

        variants = []
        for desc_key, count in counts.most_common():
            forms = raw_forms.get(desc_key)
            raw = forms.most_common(1)[0][0] if forms else ""
            variants.append(
                Variant(
                    desc_key=desc_key,
                    description=display_description(raw),
                    count=count,
                    sample_tables=samples.get(desc_key, []),
                )
            )

        group = ColumnGroup(
            name_key=name_key,
            column_name=display_name,
            scope_key=scope_key,
            variants=variants,
        )
        if truncated:
            group.canonical_source = "truncated"
        return group

    def _classify(self, group: ColumnGroup) -> None:
        cfg = self.config
        described = group.described_variants

        if group.occurrences < cfg.min_occurrences:
            group.status = STATUS_IGNORED
            if described:
                group.canonical = described[0].description
                group.canonical_source = "single"
            return

        glossary_text = cfg.glossary_index.get(group.name_key)
        if glossary_text is not None:
            group.canonical = display_description(glossary_text)
            group.canonical_source = "glossary"
            approved = normalize_description(glossary_text, cfg.desc_match)
            off_glossary = [v for v in described if v.desc_key != approved]
            if off_glossary:
                group.status = STATUS_GLOSSARY_MISMATCH
                if len(described) > 1:
                    lo, hi = pairwise_bounds(
                        [v.desc_key for v in described[:MAX_VARIANTS_COMPARED]]
                    )
                    group.min_similarity, group.max_similarity = round(lo, 4), round(hi, 4)
                return
            group.status = self._missing_status(group) or STATUS_OK
            return

        if described:
            best = max(described, key=lambda v: (v.count, len(v.description), v.description))
            group.canonical = best.description
            group.canonical_source = "majority" if len(described) > 1 else "single"

        if not described:
            group.status = STATUS_MISSING_ALL if cfg.report_missing else STATUS_OK
            return

        if len(described) == 1:
            group.status = self._missing_status(group) or STATUS_OK
            return

        keys = [v.desc_key for v in described[:MAX_VARIANTS_COMPARED]]
        lo, hi = pairwise_bounds(keys)
        group.min_similarity, group.max_similarity = round(lo, 4), round(hi, 4)
        group.status = (
            STATUS_CONFLICT_WORDING
            if lo >= cfg.similarity_threshold
            else STATUS_CONFLICT_SEMANTIC
        )

    def _missing_status(self, group: ColumnGroup) -> Optional[str]:
        if group.missing_count and self.config.report_missing:
            return STATUS_MISSING_SOME
        return None


def _group_row(group: ColumnGroup) -> Tuple:
    variants = [
        {
            "description": v.description,
            "count": v.count,
            "tables": v.sample_tables,
            "empty": v.is_empty,
        }
        for v in group.variants
    ]
    return (
        group.scope_key,
        group.name_key,
        group.column_name,
        group.status,
        group.occurrences,
        group.distinct_descriptions,
        group.missing_count,
        group.canonical,
        group.canonical_source,
        group.min_similarity,
        group.max_similarity,
        json.dumps(variants, ensure_ascii=False),
    )
