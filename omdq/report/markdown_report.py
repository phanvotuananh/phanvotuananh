"""Human-readable summaries: a Markdown file, and a terminal rendering."""

from __future__ import annotations

import os
import shutil
from typing import Iterable, List, Optional

from ..config import STATUS_ORDER, Config
from ..models import Summary

STATUS_LABEL = {
    "ok": "OK",
    "ignored": "Ignored",
    "missing_some": "Missing on some tables",
    "missing_all": "No description anywhere",
    "conflict_wording": "Conflict (wording only)",
    "conflict_semantic": "Conflict (different meaning)",
    "glossary_mismatch": "Does not match glossary",
}

STATUS_ICON = {
    "ok": "✅",
    "ignored": "➖",
    "missing_some": "⚠️",
    "missing_all": "⚠️",
    "conflict_wording": "🟡",
    "conflict_semantic": "🔴",
    "glossary_mismatch": "🟠",
}


def _ordered_statuses(summary: Summary) -> List[str]:
    present = [s for s in STATUS_ORDER if s in summary.by_status]
    extra = [s for s in summary.by_status if s not in STATUS_ORDER]
    return list(reversed(present)) + extra


def write_markdown(
    path,
    store,
    summary: Summary,
    config: Config,
    statuses: Optional[Iterable[str]] = None,
    limit: Optional[int] = 200,
) -> None:
    lines: List[str] = []
    lines.append("# OpenMetadata description check")
    lines.append("")
    lines.append(
        f"Scanned **{summary.columns_scanned:,}** columns across "
        f"**{summary.tables_scanned:,}** tables in {summary.duration_seconds:.1f}s "
        f"and found **{summary.groups:,}** distinct column names."
    )
    lines.append("")
    lines.append(f"Uniqueness scope: `{summary.scope}`")
    if summary.sources:
        lines.append("")
        lines.append("Sources: " + ", ".join(f"`{s}`" for s in summary.sources))
    lines.append("")
    lines.append("| Status | Column names |")
    lines.append("| --- | ---: |")
    for status in _ordered_statuses(summary):
        label = STATUS_LABEL.get(status, status)
        lines.append(f"| {STATUS_ICON.get(status, '')} {label} | {summary.by_status[status]:,} |")
    lines.append("")
    lines.append(f"**Violations: {summary.violations:,} column names.**")
    lines.append("")

    shown = 0
    lines.append("## Column names needing attention")
    lines.append("")
    for group in store.iter_groups(statuses=statuses, limit=limit):
        shown += 1
        icon = STATUS_ICON.get(group["status"], "")
        lines.append(
            f"### {icon} `{group['column_name']}`"
            + (f" — scope `{group['scope_key']}`" if group["scope_key"] else "")
        )
        lines.append("")
        lines.append(
            f"{STATUS_LABEL.get(group['status'], group['status'])} · "
            f"{group['occurrences']:,} occurrences · "
            f"{group['distinct_descriptions']} distinct descriptions"
            + (
                f" · lowest similarity {group['min_similarity']:.2f}"
                if group["min_similarity"] is not None
                else ""
            )
        )
        lines.append("")
        if group["canonical"]:
            lines.append(
                f"Suggested ({group['canonical_source']}): **{group['canonical']}**"
            )
            lines.append("")
        lines.append("| Description | Tables | Examples |")
        lines.append("| --- | ---: | --- |")
        for variant in group["variants"]:
            text = "_(no description)_" if variant["empty"] else _escape(variant["description"])
            examples = ", ".join(f"`{t}`" for t in variant["tables"][:3])
            lines.append(f"| {text} | {variant['count']:,} | {examples} |")
        lines.append("")

    if shown == 0:
        lines.append("Nothing to report. Every column name has a single description.")
        lines.append("")

    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))


def render_console(
    store,
    summary: Summary,
    config: Config,
    statuses: Optional[Iterable[str]] = None,
    limit: int = 15,
    color: bool = True,
) -> str:
    """Compact terminal report."""
    width = shutil.get_terminal_size((100, 24)).columns
    width = max(60, min(width, 140))
    c = _Colors(color)
    out: List[str] = []

    out.append(c.bold("OpenMetadata description check"))
    out.append(
        f"  {summary.columns_scanned:,} columns · {summary.tables_scanned:,} tables · "
        f"{summary.groups:,} distinct column names · {summary.duration_seconds:.1f}s"
    )
    out.append("")
    for status in _ordered_statuses(summary):
        count = summary.by_status[status]
        label = STATUS_LABEL.get(status, status)
        painter = c.red if status.startswith("conflict") or status == "glossary_mismatch" else (
            c.yellow if status.startswith("missing") else c.dim
        )
        if status == "ok":
            painter = c.green
        out.append(f"  {painter(label.ljust(30))} {count:>10,}")
    out.append("")

    shown = 0
    for group in store.iter_groups(statuses=statuses, limit=limit):
        shown += 1
        header = f"{group['column_name']}"
        if group["scope_key"]:
            header += f"  [{group['scope_key']}]"
        out.append(
            c.bold(header)
            + c.dim(
                f"  ({group['occurrences']:,} occurrences, "
                f"{group['distinct_descriptions']} descriptions)"
            )
        )
        for variant in group["variants"]:
            text = "(no description)" if variant["empty"] else variant["description"]
            out.append(f"    {variant['count']:>6,} x  {_clip(text, width - 20)}")
            if variant["tables"]:
                out.append(c.dim(f"             e.g. {_clip(variant['tables'][0], width - 25)}"))
        if group["canonical"]:
            out.append(c.green(f"    suggest: {_clip(group['canonical'], width - 16)}"))
        out.append("")

    total = summary.violations
    if total == 0:
        out.append(c.green("  No conflicts. Every column name has one description."))
    elif shown < total:
        out.append(c.dim(f"  … {total - shown:,} more. Write a full report with --out."))
    return "\n".join(out)


def _clip(text: str, width: int) -> str:
    text = (text or "").replace("\n", " ")
    return text if len(text) <= width else text[: width - 1] + "…"


def _escape(text: str) -> str:
    return (text or "").replace("|", "\\|").replace("\n", " ")


class _Colors:
    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled and os.environ.get("NO_COLOR") is None

    def _wrap(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.enabled else text

    def bold(self, t: str) -> str:
        return self._wrap("1", t)

    def dim(self, t: str) -> str:
        return self._wrap("2", t)

    def red(self, t: str) -> str:
        return self._wrap("31", t)

    def green(self, t: str) -> str:
        return self._wrap("32", t)

    def yellow(self, t: str) -> str:
        return self._wrap("33", t)
