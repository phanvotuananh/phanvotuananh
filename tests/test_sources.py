"""Every export shape a user might hand us."""

import gzip
import json

import pytest

from omdq.sources.base import SourceError, records_from_table
from omdq.sources.file_source import FileSource, stream_json_values


@pytest.fixture
def tables(table_entity):
    return [
        table_entity("orders", [("customer_id", "Ma khach hang"), ("amount", "So tien")]),
        table_entity("payments", [("customer_id", "Ma so khach hang"), ("amount", "So tien")]),
    ]


class TestEntityParsing:
    def test_context_comes_from_relationship_fields(self, table_entity):
        records = list(records_from_table(table_entity("orders", [("id", "x")])))
        record = records[0]
        assert (record.service, record.database, record.db_schema) == ("mysql", "sales", "dbo")
        assert record.table_fqn == "mysql.sales.dbo.orders"

    def test_context_falls_back_to_the_fqn(self):
        entity = {
            "fullyQualifiedName": "svc.db.sch.tbl",
            "columns": [{"name": "c", "description": "d"}],
        }
        record = next(iter(records_from_table(entity)))
        assert (record.service, record.database, record.db_schema) == ("svc", "db", "sch")

    def test_struct_children_are_flattened_to_their_leaf_name(self):
        entity = {
            "fullyQualifiedName": "s.d.sc.t",
            "columns": [
                {
                    "name": "address",
                    "dataType": "STRUCT",
                    "children": [{"name": "city", "description": "Thanh pho"}],
                }
            ],
        }
        records = list(records_from_table(entity))
        leaf = records[-1]
        assert leaf.column_name == "city"
        assert leaf.column_path == "address.city"
        assert leaf.column_fqn == "s.d.sc.t.address.city"

    def test_columns_without_a_name_are_dropped(self):
        entity = {"fullyQualifiedName": "s.d.sc.t", "columns": [{"description": "orphan"}]}
        assert list(records_from_table(entity)) == []


class TestFileShapes:
    def _check(self, path, expected=4):
        records = list(FileSource(path))
        assert len(records) == expected
        assert records[0].column_name == "customer_id"
        assert records[0].description == "Ma khach hang"
        return records

    def test_rest_envelope(self, tables, write_json_file):
        self._check(write_json_file("e.json", {"data": tables, "paging": {"total": 2}}))

    def test_bare_array(self, tables, write_json_file):
        self._check(write_json_file("a.json", tables))

    def test_single_entity(self, tables, write_json_file):
        self._check(write_json_file("s.json", tables[0]), expected=2)

    def test_elasticsearch_hits(self, tables, write_json_file):
        payload = {"hits": {"hits": [{"_source": t} for t in tables]}}
        self._check(write_json_file("es.json", payload))

    def test_json_lines(self, tables, tmp_path):
        path = tmp_path / "l.jsonl"
        path.write_text(
            "\n".join(json.dumps(t, ensure_ascii=False) for t in tables), encoding="utf-8"
        )
        self._check(str(path))

    def test_gzipped(self, tables, tmp_path):
        path = tmp_path / "a.json.gz"
        with gzip.open(path, "wt", encoding="utf-8") as fh:
            fh.write(json.dumps(tables, ensure_ascii=False))
        self._check(str(path))

    def test_flat_csv(self, tmp_path):
        path = tmp_path / "f.csv"
        path.write_text(
            "table_fqn,column_name,description\n"
            "mysql.sales.dbo.orders,customer_id,Ma khach hang\n"
            "mysql.sales.dbo.payments,customer_id,Ma so khach hang\n",
            encoding="utf-8",
        )
        records = self._check(str(path), expected=2)
        assert records[0].table_fqn == "mysql.sales.dbo.orders"

    def test_openmetadata_column_csv(self, tmp_path):
        path = tmp_path / "om.csv"
        path.write_text(
            "column.fullyQualifiedName,column.description,column.dataTypeDisplay\n"
            "mysql.sales.dbo.orders.customer_id,Ma khach hang,varchar(50)\n"
            "mysql.sales.dbo.payments.customer_id,Ma so khach hang,varchar(50)\n",
            encoding="utf-8",
        )
        records = self._check(str(path), expected=2)
        assert records[0].table_fqn == "mysql.sales.dbo.orders"
        assert records[0].data_type == "varchar(50)"

    def test_semicolon_delimited_csv(self, tmp_path):
        path = tmp_path / "semi.csv"
        path.write_text(
            "table_fqn;column_name;description\n"
            "a.b.c.orders;customer_id;Ma khach hang\n"
            "a.b.c.payments;customer_id;Ma so khach hang\n",
            encoding="utf-8",
        )
        self._check(str(path), expected=2)


class TestCsvOverrides:
    def test_unrecognised_headers_are_reported_clearly(self, tmp_path):
        path = tmp_path / "x.csv"
        path.write_text("truong;dien_giai\ncustomer_id;Ma KH\n", encoding="utf-8")
        with pytest.raises(SourceError, match="column-name header"):
            list(FileSource(str(path)))

    def test_map_overrides_detection(self, tmp_path):
        path = tmp_path / "x.csv"
        path.write_text("truong,ghi_chu\ncustomer_id,Ma KH\n", encoding="utf-8")
        source = FileSource(
            str(path),
            table_fqn="svc.db.sch.orders",
            field_map={"column": "truong", "description": "ghi_chu"},
        )
        record = next(iter(source))
        assert record.column_name == "customer_id"
        assert record.description == "Ma KH"
        assert record.table_fqn == "svc.db.sch.orders"

    def test_a_vietnamese_description_header_is_detected(self, tmp_path):
        path = tmp_path / "vn.csv"
        path.write_text("column_name,dien_giai\ncustomer_id,Ma KH\n", encoding="utf-8")
        assert next(iter(FileSource(str(path)))).description == "Ma KH"


class TestStreaming:
    def test_an_array_larger_than_the_read_buffer_streams(self, tmp_path):
        """Values must not need to fit in one read to be decoded."""
        entities = [
            {
                "fullyQualifiedName": f"s.d.sc.t{i}",
                "columns": [{"name": "c", "description": "x" * 500}],
            }
            for i in range(4000)
        ]
        path = tmp_path / "big.json"
        path.write_text(json.dumps({"data": entities}), encoding="utf-8")
        assert path.stat().st_size > 1 << 21  # comfortably past two buffers
        assert len(list(FileSource(str(path)))) == 4000

    def test_jsonl_longer_than_the_buffer_streams(self, tmp_path):
        path = tmp_path / "big.jsonl"
        with open(path, "w", encoding="utf-8") as fh:
            for i in range(4000):
                fh.write(
                    json.dumps(
                        {
                            "fullyQualifiedName": f"s.d.sc.t{i}",
                            "columns": [{"name": "c", "description": "y" * 500}],
                        }
                    )
                    + "\n"
                )
        assert len(list(FileSource(str(path)))) == 4000

    def test_truncated_json_is_an_error_not_silence(self, tmp_path):
        path = tmp_path / "bad.json"
        path.write_text('[{"name": "a", "columns": [{"name": "c"', encoding="utf-8")
        with pytest.raises(SourceError, match="truncated or malformed"):
            list(FileSource(str(path)))

    def test_empty_file_yields_nothing(self, tmp_path):
        path = tmp_path / "empty.json"
        path.write_text("", encoding="utf-8")
        assert list(FileSource(str(path))) == []

    def test_missing_file_is_rejected_up_front(self):
        with pytest.raises(SourceError, match="not found"):
            FileSource("/nonexistent/export.json")

    def test_stream_helper_handles_concatenated_objects(self, tmp_path):
        path = tmp_path / "c.json"
        path.write_text('{"a": 1}\n{"a": 2}\n{"a": 3}', encoding="utf-8")
        with open(path, encoding="utf-8") as fh:
            assert [v["a"] for v in stream_json_values(fh)] == [1, 2, 3]
