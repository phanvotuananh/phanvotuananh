"""Command line entry point."""

from __future__ import annotations

import argparse
import glob
import os
import sys
import tempfile
from typing import Any, Iterator, List, Optional, Sequence

from . import __version__
from .analyzer import Analyzer
from .config import (
    DEFAULT_FAIL_ON,
    STATUS_ORDER,
    Config,
    ConfigError,
)
from .mcp_config import McpConfigError, connection_from_file
from .models import ColumnRecord
from .report import render_console, write_csv, write_fix_csv, write_html, write_json, write_markdown
from .sources.base import SourceError
from .sources.file_source import FileSource
from .sources.rest_source import RestSource

EXIT_OK = 0
EXIT_VIOLATIONS = 1
EXIT_ERROR = 2


# --------------------------------------------------------------------------
# Argument parsing
# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="omdq",
        description=(
            "Check that one column name carries one description across every "
            "table in OpenMetadata."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=EPILOG,
    )
    parser.add_argument("--version", action="version", version=f"omdq {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    scan = sub.add_parser("scan", help="run the description check")
    _add_source_args(scan)
    _add_rule_args(scan)
    _add_output_args(scan)
    scan.set_defaults(func=cmd_scan)

    check = sub.add_parser("check-connection", help="verify an mcp.json / host reaches OpenMetadata")
    _add_source_args(check)
    check.set_defaults(func=cmd_check_connection)

    init = sub.add_parser("init-config", help="write a starter rules file")
    init.add_argument("path", nargs="?", default="omdq.yaml")
    init.add_argument("--force", action="store_true")
    init.set_defaults(func=cmd_init_config)

    sample = sub.add_parser("sample", help="generate a synthetic export for testing")
    sample.add_argument("path")
    sample.add_argument("--tables", type=int, default=1000)
    sample.add_argument("--columns-per-table", type=int, default=25)
    sample.add_argument("--conflict-rate", type=float, default=0.05)
    sample.add_argument("--missing-rate", type=float, default=0.08)
    sample.add_argument("--seed", type=int, default=7)
    sample.add_argument("--extra-names", type=int, default=0,
                        help="invent this many additional column names")
    sample.set_defaults(func=cmd_sample)

    return parser


def _add_source_args(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("source")
    g.add_argument("--file", "-f", action="append", default=[], metavar="PATH",
                   help="exported file to read; repeatable, globs allowed")
    g.add_argument("--mcp-config", metavar="PATH",
                   help="mcp.json holding the OpenMetadata connection")
    g.add_argument("--mcp-server", metavar="NAME",
                   help="which server in the mcp.json to use")
    g.add_argument("--mcp-tool", metavar="NAME", help="MCP tool to page through")
    g.add_argument("--transport", choices=("auto", "rest", "mcp"), default="auto",
                   help="auto uses the mcp.json credentials against the REST API")
    g.add_argument("--host", metavar="URL", help="OpenMetadata host, e.g. http://localhost:8585")
    g.add_argument("--token", metavar="JWT", help="OpenMetadata JWT (or $OPENMETADATA_JWT_TOKEN)")
    g.add_argument("--service", help="restrict to one service")
    g.add_argument("--database", help="restrict to one database")
    g.add_argument("--schema", dest="db_schema", help="restrict to one schema")
    g.add_argument("--page-size", type=int, default=500)
    g.add_argument("--max-tables", type=int, help="stop after this many tables")
    g.add_argument("--include-deleted", action="store_true")
    g.add_argument("--insecure", action="store_true", help="skip TLS verification")
    g.add_argument("--table-fqn", help="table name for a single-table CSV export")
    g.add_argument("--map", action="append", default=[], metavar="FIELD=HEADER",
                   help="override CSV header detection, e.g. --map description=Mo_ta")


def _add_rule_args(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("rules")
    g.add_argument("--config", "-c", metavar="PATH", help="rules file (YAML or JSON)")
    g.add_argument("--scope", choices=("global", "service", "database", "schema"),
                   help="where a name must be unique (default global)")
    g.add_argument("--name-match", choices=("exact", "case_insensitive", "canonical"))
    g.add_argument("--desc-match", choices=("exact", "trimmed", "loose"))
    g.add_argument("--similarity", type=float, metavar="0..1",
                   help="above this, differing descriptions count as wording only")
    g.add_argument("--min-occurrences", type=int)
    g.add_argument("--ignore-column", action="append", default=[], metavar="GLOB")
    g.add_argument("--ignore-table", action="append", default=[], metavar="GLOB")
    g.add_argument("--glossary", metavar="PATH", help="approved wording, name -> description")
    g.add_argument("--no-missing", action="store_true", help="do not report empty descriptions")
    g.add_argument("--fail-on", metavar="STATUS,...",
                   help=f"statuses that set exit code 1 (default {','.join(DEFAULT_FAIL_ON)})")


def _add_output_args(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("output")
    g.add_argument("--out", "-o", metavar="DIR", help="write report.json/.csv/.md/.html here")
    g.add_argument("--format", metavar="FMT,...", default="json,csv,markdown,html")
    g.add_argument("--fix-csv", metavar="PATH", help="every occurrence to change, and to what")
    g.add_argument("--limit", type=int, default=2000, help="max findings in file reports")
    g.add_argument("--top", type=int, default=15, help="findings shown in the terminal")
    g.add_argument("--db", metavar="PATH", help="staging database (default: a temp file)")
    g.add_argument("--keep-db", action="store_true", help="do not delete the staging database")
    g.add_argument("--cache-mb", type=int, default=128,
                   help="SQLite page cache for the staging database (default 128)")
    g.add_argument("--quiet", "-q", action="store_true")
    g.add_argument("--no-color", action="store_true")


EPILOG = """
examples:
  omdq scan -f export.json -o out/
  omdq scan --mcp-config mcp.json -o out/ --fix-csv fixes.csv
  omdq scan --host http://localhost:8585 --token $OM_JWT --scope database
  omdq scan -f 'exports/*.json' -c omdq.yaml --fail-on conflict_semantic

exit codes:
  0  no violations
  1  violations found
  2  the scan could not run
"""


# --------------------------------------------------------------------------
# Config assembly
# --------------------------------------------------------------------------


def build_config(args: argparse.Namespace) -> Config:
    cfg = Config.load(getattr(args, "config", None))
    if getattr(args, "scope", None):
        cfg.scope = args.scope
    if getattr(args, "name_match", None):
        cfg.name_match = args.name_match
    if getattr(args, "desc_match", None):
        cfg.desc_match = args.desc_match
    if getattr(args, "similarity", None) is not None:
        cfg.similarity_threshold = args.similarity
    if getattr(args, "min_occurrences", None) is not None:
        cfg.min_occurrences = args.min_occurrences
    cfg.ignore_columns += list(getattr(args, "ignore_column", []) or [])
    cfg.ignore_tables += list(getattr(args, "ignore_table", []) or [])
    if getattr(args, "no_missing", False):
        cfg.report_missing = False
    if getattr(args, "glossary", None):
        extra = Config.from_dict({"glossary_file": args.glossary})
        cfg.glossary.update(extra.glossary)
    if getattr(args, "fail_on", None):
        cfg.fail_on = [s.strip() for s in args.fail_on.split(",") if s.strip()]
    cfg.validate()
    return cfg


def build_sources(args: argparse.Namespace, on_progress) -> List[Any]:
    sources: List[Any] = []
    field_map = {}
    for item in getattr(args, "map", []) or []:
        if "=" not in item:
            raise SourceError(f"--map needs FIELD=HEADER, got {item!r}")
        key, value = item.split("=", 1)
        field_map[key.strip().lower()] = value.strip()

    paths: List[str] = []
    for pattern in args.file or []:
        matches = sorted(glob.glob(pattern)) or ([pattern] if os.path.exists(pattern) else [])
        if not matches:
            raise SourceError(f"no file matched {pattern!r}")
        paths.extend(matches)
    for path in paths:
        sources.append(
            FileSource(path, table_fqn=args.table_fqn, field_map=field_map)
        )

    connection = None
    if args.mcp_config:
        connection = connection_from_file(args.mcp_config, args.mcp_server)
    if args.host or (connection is None and os.environ.get("OPENMETADATA_HOST_PORT")):
        from .mcp_config import OpenMetadataConnection

        host = args.host or os.environ["OPENMETADATA_HOST_PORT"]
        connection = OpenMetadataConnection(
            host_port=host,
            token=args.token or os.environ.get("OPENMETADATA_JWT_TOKEN"),
            server_name="cli",
            transport="rest",
        )
    if connection is not None:
        if args.host:
            connection.host_port = args.host
        if args.token:
            connection.token = args.token
        if args.insecure:
            connection.verify_ssl = False
        sources.append(_server_source(args, connection, on_progress))

    if not sources:
        raise SourceError(
            "nothing to scan. Give --file, --mcp-config, or --host."
        )
    return sources


def _server_source(args: argparse.Namespace, connection, on_progress):
    if args.transport == "mcp":
        from .sources.mcp_source import McpSource

        return McpSource(
            connection,
            page_size=min(args.page_size, 200),
            max_tables=args.max_tables,
            tool=args.mcp_tool,
            progress=on_progress,
        )
    return RestSource(
        connection.host_port,
        token=connection.token,
        page_size=args.page_size,
        service=args.service,
        database=args.database,
        db_schema=args.db_schema,
        include_deleted=args.include_deleted,
        verify_ssl=connection.verify_ssl,
        max_tables=args.max_tables,
        progress=on_progress,
    )


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------


def cmd_scan(args: argparse.Namespace) -> int:
    from .store import ColumnStore

    quiet = args.quiet
    log = _logger(quiet)

    cfg = build_config(args)
    sources = build_sources(args, on_progress=lambda n: log(f"  fetched {n:,} tables", rewrite=True))

    db_path = args.db
    temp_db = None
    if not db_path:
        temp_db = tempfile.NamedTemporaryFile(prefix="omdq-", suffix=".db", delete=False)
        temp_db.close()
        db_path = temp_db.name

    store = ColumnStore(db_path, cache_mb=args.cache_mb)
    analyzer = Analyzer(cfg, store)
    try:
        log(f"Reading from {len(sources)} source(s)…")
        total = analyzer.ingest(
            _chain(sources, log),
            progress=lambda n: log(f"  read {n:,} columns", rewrite=True),
        )
        log(f"  read {total:,} columns from {store.table_count:,} tables")
        if total == 0:
            _err("No columns found. Check the source file or the --map overrides.")
            return EXIT_ERROR

        log("Comparing descriptions…")
        summary = analyzer.analyze(
            progress=lambda n: log(f"  checked {n:,} column names", rewrite=True)
        )
        summary.sources = [s.name for s in sources]
        if analyzer.skipped_columns:
            log(f"  skipped {analyzer.skipped_columns:,} columns via ignore rules")

        report_statuses = [s for s in STATUS_ORDER if s not in ("ok", "ignored")]
        _write_reports(args, store, summary, cfg, report_statuses, log)

        if not quiet:
            print()
            print(
                render_console(
                    store, summary, cfg, statuses=report_statuses,
                    limit=args.top, color=not args.no_color,
                )
            )
        failing = store.count_groups(statuses=cfg.fail_on)
        if failing:
            _err(f"\n{failing:,} column names fail on {','.join(cfg.fail_on)}.")
            return EXIT_VIOLATIONS
        return EXIT_OK
    finally:
        store.close()
        if temp_db and not args.keep_db:
            try:
                os.unlink(db_path)
            except OSError:
                pass
        elif args.keep_db:
            log(f"  staging database kept at {db_path}")


def _write_reports(args, store, summary, cfg, statuses, log) -> None:
    formats = [f.strip().lower() for f in (args.format or "").split(",") if f.strip()]
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        targets = {
            "json": os.path.join(args.out, "report.json"),
            "csv": os.path.join(args.out, "report.csv"),
            "markdown": os.path.join(args.out, "report.md"),
            "md": os.path.join(args.out, "report.md"),
            "html": os.path.join(args.out, "report.html"),
        }
        written = set()
        for fmt in formats:
            path = targets.get(fmt)
            if not path or path in written:
                continue
            written.add(path)
            if fmt == "json":
                write_json(path, store, summary, cfg, statuses, args.limit)
            elif fmt == "csv":
                write_csv(path, store, summary, cfg, statuses, args.limit)
            elif fmt in ("markdown", "md"):
                write_markdown(path, store, summary, cfg, statuses, args.limit)
            elif fmt == "html":
                write_html(path, store, summary, cfg, statuses, args.limit)
            log(f"  wrote {path}")

    if args.fix_csv:
        rows = write_fix_csv(args.fix_csv, store, cfg, statuses, args.limit)
        log(f"  wrote {args.fix_csv} ({rows:,} columns to update)")


def cmd_check_connection(args: argparse.Namespace) -> int:
    if args.mcp_config:
        connection = connection_from_file(args.mcp_config, args.mcp_server)
    elif args.host:
        from .mcp_config import OpenMetadataConnection

        connection = OpenMetadataConnection(
            host_port=args.host,
            token=args.token or os.environ.get("OPENMETADATA_JWT_TOKEN"),
            server_name="cli",
            transport="rest",
        )
    else:
        _err("give --mcp-config or --host")
        return EXIT_ERROR

    details = connection.redacted()
    print(f"server      {details['server_name']} ({details['transport']})")
    print(f"host        {details['host_port']}")
    print(f"token       {details['token']}")
    source = RestSource(
        connection.host_port, token=connection.token,
        verify_ssl=connection.verify_ssl and not args.insecure,
    )
    info = source.check()
    print(f"reachable   yes, OpenMetadata {info['version']}")
    print(f"tables      {info['tables']:,}" if info["tables"] is not None else "tables      unknown")
    return EXIT_OK


def cmd_init_config(args: argparse.Namespace) -> int:
    from .templates import STARTER_CONFIG

    if os.path.exists(args.path) and not args.force:
        _err(f"{args.path} already exists; pass --force to overwrite")
        return EXIT_ERROR
    with open(args.path, "w", encoding="utf-8") as fh:
        fh.write(STARTER_CONFIG)
    print(f"wrote {args.path}")
    return EXIT_OK


def cmd_sample(args: argparse.Namespace) -> int:
    from .sampledata import write_sample

    stats = write_sample(
        args.path,
        tables=args.tables,
        columns_per_table=args.columns_per_table,
        conflict_rate=args.conflict_rate,
        missing_rate=args.missing_rate,
        seed=args.seed,
        extra_names=args.extra_names,
    )
    print(
        f"wrote {args.path}: {stats['tables']:,} tables, {stats['columns']:,} columns, "
        f"{stats['distinct_names']:,} distinct column names, "
        f"{stats['conflicting_names']:,} of them deliberately given conflicting "
        f"descriptions"
    )
    return EXIT_OK


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _chain(sources: Sequence[Any], log) -> Iterator[ColumnRecord]:
    for source in sources:
        log(f"  {source.name}")
        yield from source


def _logger(quiet: bool):
    state = {"rewriting": False}

    def log(message: str, rewrite: bool = False) -> None:
        if quiet:
            return
        if rewrite and sys.stderr.isatty():
            sys.stderr.write("\r" + message.ljust(60))
            sys.stderr.flush()
            state["rewriting"] = True
            return
        if state["rewriting"]:
            sys.stderr.write("\n")
            state["rewriting"] = False
        if not rewrite:
            sys.stderr.write(message + "\n")
            sys.stderr.flush()

    return log


def _err(message: str) -> None:
    sys.stderr.write(message.rstrip() + "\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ConfigError, McpConfigError, SourceError) as exc:
        _err(f"error: {exc}")
        return EXIT_ERROR
    except KeyboardInterrupt:
        _err("interrupted")
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
