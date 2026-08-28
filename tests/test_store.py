"""The staging store, including the cursor-grouping the analyser depends on."""

import pytest

from omdq.store import ColumnStore
from tests.conftest import make_record


@pytest.fixture
def store():
    s = ColumnStore()
    yield s
    s.close()


def fill(store, rows):
    for column, description, table in rows:
        record = make_record(column, description, table)
        store.add(record, "", column, description.strip().lower())
    store.finish_ingest()


class TestGrouping:
    def test_rows_arrive_grouped_by_name(self, store):
        fill(store, [
            ("b_col", "x", "t1"), ("a_col", "y", "t2"),
            ("b_col", "z", "t3"), ("a_col", "y", "t4"),
        ])
        seen = {name: len(list(rows)) for _, name, _, rows in store.iter_name_groups()}
        assert seen == {"a_col": 2, "b_col": 2}

    @pytest.mark.parametrize("consume", ["none", "partial", "all"])
    def test_every_group_is_yielded_however_much_the_caller_reads(self, store, consume):
        """The iterator shares one cursor, so it must drain what a caller skips."""
        fill(store, [(name, "d", f"t{i}") for name in "abc" for i in range(5)])
        names = []
        for _, name, _, rows in store.iter_name_groups():
            if consume == "partial":
                next(rows)
            elif consume == "all":
                list(rows)
            names.append(name)
        assert names == ["a", "b", "c"]

    def test_an_empty_store_yields_no_groups(self, store):
        store.finish_ingest()
        assert list(store.iter_name_groups()) == []


class TestCounts:
    def test_columns_and_tables_are_counted(self, store):
        fill(store, [("a", "d", "t1"), ("b", "d", "t1"), ("a", "d", "t2")])
        assert store.column_count == 3
        assert store.table_count == 2


class TestOccurrences:
    def test_occurrences_come_back_for_one_name(self, store):
        fill(store, [("amount", "x", "t1"), ("amount", "y", "t2"), ("other", "z", "t3")])
        rows = list(store.iter_occurrences("amount"))
        assert len(rows) == 2
        assert {r[2] for r in rows} == {"x", "y"}


class TestMeta:
    def test_round_trip(self, store):
        store.set_meta("run", {"tables": 5})
        assert store.get_meta("run") == {"tables": 5}
        assert store.get_meta("absent", "fallback") == "fallback"
