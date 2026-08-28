"""Run configuration: what counts as a match, what to skip, what fails a run."""

from __future__ import annotations

import fnmatch
import json
import os
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

from .normalize import DESC_MATCH_MODES, NAME_MATCH_MODES, normalize_name

# Ordered loosest to most severe; used for sorting and for --fail-on.
STATUS_OK = "ok"
STATUS_IGNORED = "ignored"
STATUS_MISSING_SOME = "missing_some"
STATUS_MISSING_ALL = "missing_all"
STATUS_CONFLICT_WORDING = "conflict_wording"
STATUS_CONFLICT_SEMANTIC = "conflict_semantic"
STATUS_GLOSSARY_MISMATCH = "glossary_mismatch"

STATUS_ORDER = [
    STATUS_OK,
    STATUS_IGNORED,
    STATUS_MISSING_SOME,
    STATUS_MISSING_ALL,
    STATUS_CONFLICT_WORDING,
    STATUS_GLOSSARY_MISMATCH,
    STATUS_CONFLICT_SEMANTIC,
]
STATUS_RANK = {s: i for i, s in enumerate(STATUS_ORDER)}

SCOPES = ("global", "service", "database", "schema")

DEFAULT_PLACEHOLDERS = [
    "tbd", "todo", "n/a", "na", "none", "null", "-", "--", "?",
    "no description", "khong co mo ta", "chua co mo ta", "dang cap nhat",
]

DEFAULT_FAIL_ON = [
    STATUS_CONFLICT_SEMANTIC,
    STATUS_CONFLICT_WORDING,
    STATUS_GLOSSARY_MISMATCH,
]


class ConfigError(ValueError):
    """Raised for a config file that cannot be honoured."""


@dataclass
class Config:
    name_match: str = "case_insensitive"
    desc_match: str = "loose"
    similarity_threshold: float = 0.90
    scope: str = "global"

    placeholders: List[str] = field(default_factory=lambda: list(DEFAULT_PLACEHOLDERS))
    treat_placeholder_as_missing: bool = True

    ignore_columns: List[str] = field(default_factory=list)
    ignore_tables: List[str] = field(default_factory=list)
    ignore_services: List[str] = field(default_factory=list)
    include_tables: List[str] = field(default_factory=list)
    include_services: List[str] = field(default_factory=list)

    min_occurrences: int = 2
    report_missing: bool = True
    max_sample_tables: int = 5

    glossary: Dict[str, str] = field(default_factory=dict)
    fail_on: List[str] = field(default_factory=lambda: list(DEFAULT_FAIL_ON))

    # ---------------------------------------------------------------- loading

    @classmethod
    def load(cls, path: Optional[str]) -> "Config":
        if not path:
            return cls()
        if not os.path.exists(path):
            raise ConfigError(f"config file not found: {path}")
        raw = _read_structured(path)
        if not isinstance(raw, dict):
            raise ConfigError(f"config must be a mapping: {path}")
        return cls.from_dict(raw, base_dir=os.path.dirname(os.path.abspath(path)))

    @classmethod
    def from_dict(cls, raw: Dict[str, Any], base_dir: str = ".") -> "Config":
        cfg = cls()
        matching = raw.get("matching") or {}
        cfg.name_match = matching.get("name_match", cfg.name_match)
        cfg.desc_match = matching.get("desc_match", cfg.desc_match)
        cfg.similarity_threshold = float(
            matching.get("similarity_threshold", cfg.similarity_threshold)
        )
        cfg.scope = raw.get("scope", cfg.scope)

        if "placeholders" in raw and raw["placeholders"] is not None:
            cfg.placeholders = [str(p) for p in raw["placeholders"]]
        cfg.treat_placeholder_as_missing = bool(
            raw.get("treat_placeholder_as_missing", cfg.treat_placeholder_as_missing)
        )

        ignore = raw.get("ignore") or {}
        cfg.ignore_columns = list(ignore.get("columns") or [])
        cfg.ignore_tables = list(ignore.get("tables") or [])
        cfg.ignore_services = list(ignore.get("services") or [])

        include = raw.get("include") or {}
        cfg.include_tables = list(include.get("tables") or [])
        cfg.include_services = list(include.get("services") or [])

        cfg.min_occurrences = int(raw.get("min_occurrences", cfg.min_occurrences))
        cfg.report_missing = bool(raw.get("report_missing", cfg.report_missing))
        cfg.max_sample_tables = int(raw.get("max_sample_tables", cfg.max_sample_tables))

        glossary = dict(raw.get("glossary") or {})
        glossary_file = raw.get("glossary_file")
        if glossary_file:
            path = glossary_file
            if not os.path.isabs(path):
                path = os.path.join(base_dir, path)
            loaded = _read_structured(path)
            if not isinstance(loaded, dict):
                raise ConfigError(f"glossary file must be a mapping: {path}")
            glossary.update({str(k): str(v) for k, v in loaded.items()})
        cfg.glossary = glossary

        if raw.get("fail_on") is not None:
            cfg.fail_on = [str(s) for s in raw["fail_on"]]

        cfg.validate()
        return cfg

    def validate(self) -> None:
        if self.name_match not in NAME_MATCH_MODES:
            raise ConfigError(
                f"name_match must be one of {NAME_MATCH_MODES}, got {self.name_match!r}"
            )
        if self.desc_match not in DESC_MATCH_MODES:
            raise ConfigError(
                f"desc_match must be one of {DESC_MATCH_MODES}, got {self.desc_match!r}"
            )
        if self.scope not in SCOPES:
            raise ConfigError(f"scope must be one of {SCOPES}, got {self.scope!r}")
        if not 0.0 <= self.similarity_threshold <= 1.0:
            raise ConfigError("similarity_threshold must be between 0 and 1")
        unknown = [s for s in self.fail_on if s not in STATUS_RANK]
        if unknown:
            raise ConfigError(f"unknown status in fail_on: {unknown}")
        # Config assembly edits the glossary after loading, so drop any index
        # built from the older contents.
        self._glossary_index = None

    # ------------------------------------------------------------- behaviour

    def glossary_key(self, column_name: str) -> str:
        return normalize_name(column_name, self.name_match)

    @property
    def glossary_index(self) -> Dict[str, str]:
        """Glossary keyed the same way column names are, built once per run."""
        if getattr(self, "_glossary_index", None) is None:
            self._glossary_index = {
                self.glossary_key(k): v for k, v in self.glossary.items()
            }
        return self._glossary_index

    def is_ignored_column(self, column_name: str) -> bool:
        return _matches_any(column_name, self.ignore_columns)

    def is_ignored_table(self, table_fqn: str, service: str) -> bool:
        if self.ignore_services and _matches_any(service, self.ignore_services):
            return True
        if self.include_services and not _matches_any(service, self.include_services):
            return True
        if self.include_tables and not _matches_any(table_fqn, self.include_tables):
            return True
        return _matches_any(table_fqn, self.ignore_tables)

    def scope_key(self, service: str, database: str, db_schema: str) -> str:
        if self.scope == "global":
            return ""
        if self.scope == "service":
            return service
        if self.scope == "database":
            return f"{service}.{database}"
        return f"{service}.{database}.{db_schema}"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "matching": {
                "name_match": self.name_match,
                "desc_match": self.desc_match,
                "similarity_threshold": self.similarity_threshold,
            },
            "scope": self.scope,
            "min_occurrences": self.min_occurrences,
            "report_missing": self.report_missing,
            "ignore": {
                "columns": self.ignore_columns,
                "tables": self.ignore_tables,
                "services": self.ignore_services,
            },
            "glossary_terms": len(self.glossary),
            "fail_on": self.fail_on,
        }


def _matches_any(value: str, patterns: Iterable[str]) -> bool:
    if not patterns:
        return False
    low = (value or "").casefold()
    return any(fnmatch.fnmatchcase(low, str(p).casefold()) for p in patterns)


def _read_structured(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        text = fh.read()
    if path.endswith((".yaml", ".yml")):
        try:
            import yaml
        except ImportError as exc:  # pragma: no cover
            raise ConfigError("PyYAML is required to read YAML config files") from exc
        return yaml.safe_load(text)
    return json.loads(text)
