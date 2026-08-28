import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from omdq.analyzer import Analyzer          # noqa: E402
from omdq.config import Config              # noqa: E402
from omdq.models import ColumnRecord        # noqa: E402
from omdq.store import ColumnStore          # noqa: E402


def make_record(column, description, table="t1", service="svc", database="db", schema="sch"):
    return ColumnRecord(
        column_name=column,
        column_path=column,
        description=description,
        table_fqn=f"{service}.{database}.{schema}.{table}",
        service=service,
        database=database,
        db_schema=schema,
        table_name=table,
        data_type="VARCHAR",
    )


@pytest.fixture
def run_check():
    """Analyse a list of (column, description, table…) tuples and index by name."""

    def _run(rows, config=None):
        cfg = config or Config()
        store = ColumnStore()
        analyzer = Analyzer(cfg, store)
        records = [
            make_record(*row) if isinstance(row, tuple) else row for row in rows
        ]
        analyzer.ingest(records)
        summary = analyzer.analyze()
        groups = {g["column_name"]: g for g in store.iter_groups(order="name")}
        return summary, groups, store

    return _run


@pytest.fixture
def table_entity():
    def _make(name, columns, service="mysql", database="sales", schema="dbo"):
        return {
            "name": name,
            "fullyQualifiedName": f"{service}.{database}.{schema}.{name}",
            "service": {"name": service},
            "database": {"name": database},
            "databaseSchema": {"name": schema},
            "columns": [
                {"name": c, "description": d, "dataType": "VARCHAR"}
                for c, d in columns
            ],
        }

    return _make


@pytest.fixture
def write_json_file(tmp_path):
    def _write(name, payload):
        path = tmp_path / name
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return str(path)

    return _write
