"""Report writers. Each one streams from the store instead of buffering."""

from .csv_report import write_csv, write_fix_csv
from .html_report import write_html
from .json_report import write_json
from .markdown_report import render_console, write_markdown

WRITERS = {
    "json": write_json,
    "csv": write_csv,
    "markdown": write_markdown,
    "md": write_markdown,
    "html": write_html,
}

__all__ = [
    "WRITERS",
    "render_console",
    "write_csv",
    "write_fix_csv",
    "write_html",
    "write_json",
    "write_markdown",
]
