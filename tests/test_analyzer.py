"""The rule itself: one column name, one description."""

import pytest

from omdq.config import Config


class TestCoreRule:
    def test_same_description_everywhere_is_ok(self, run_check):
        _, groups, _ = run_check([
            ("customer_id", "Ma khach hang", "orders"),
            ("customer_id", "Ma khach hang", "payments"),
            ("customer_id", "Ma khach hang", "invoices"),
        ])
        assert groups["customer_id"]["status"] == "ok"
        assert groups["customer_id"]["occurrences"] == 3

    def test_two_meanings_is_a_semantic_conflict(self, run_check):
        _, groups, _ = run_check([
            ("channel", "Kenh ban hang phat sinh giao dich", "orders"),
            ("channel", "Kenh cham soc khach hang xu ly yeu cau", "tickets"),
        ])
        group = groups["channel"]
        assert group["status"] == "conflict_semantic"
        assert group["distinct_descriptions"] == 2

    def test_near_identical_wording_is_the_softer_status(self, run_check):
        _, groups, _ = run_check([
            ("customer_id", "Ma dinh danh khach hang", "orders"),
            ("customer_id", "Ma dinh danh khach hang (duy nhat)", "payments"),
        ])
        assert groups["customer_id"]["status"] == "conflict_wording"

    def test_formatting_differences_are_not_conflicts(self, run_check):
        _, groups, _ = run_check([
            ("amount", "Tong tien", "a"),
            ("amount", "**Tong tien**", "b"),
            ("amount", "<p>tong tien.</p>", "c"),
            ("amount", "  TONG TIEN  ", "d"),
        ])
        assert groups["amount"]["status"] == "ok"
        assert groups["amount"]["distinct_descriptions"] == 1

    def test_the_rule_crosses_tables_and_databases(self, run_check):
        _, groups, _ = run_check([
            ("total_amount", "Tong tien VND", "orders", "mysql", "sales", "raw"),
            ("total_amount", "Tong tien USD", "invoices", "snowflake", "finance", "curated"),
        ])
        assert groups["total_amount"]["status"] == "conflict_semantic"

    def test_different_names_never_collide(self, run_check):
        _, groups, _ = run_check([
            ("customer_id", "Ma khach hang", "a"),
            ("customer_id", "Ma khach hang", "b"),
            ("order_id", "Ma don hang", "a"),
            ("order_id", "Ma don hang", "b"),
        ])
        assert {g["status"] for g in groups.values()} == {"ok"}


class TestMissing:
    def test_blank_on_some_tables(self, run_check):
        _, groups, _ = run_check([
            ("email", "Dia chi thu dien tu", "a"),
            ("email", "", "b"),
        ])
        group = groups["email"]
        assert group["status"] == "missing_some"
        assert group["missing_count"] == 1

    def test_blank_everywhere(self, run_check):
        _, groups, _ = run_check([("note", "", "a"), ("note", "   ", "b")])
        assert groups["note"]["status"] == "missing_all"

    def test_placeholders_count_as_blank(self, run_check):
        _, groups, _ = run_check([
            ("phone", "So dien thoai", "a"),
            ("phone", "TBD", "b"),
            ("phone", "n/a", "c"),
        ])
        group = groups["phone"]
        assert group["status"] == "missing_some"
        assert group["missing_count"] == 2

    def test_missing_can_be_switched_off(self, run_check):
        cfg = Config()
        cfg.report_missing = False
        _, groups, _ = run_check([("email", "Dia chi", "a"), ("email", "", "b")], cfg)
        assert groups["email"]["status"] == "ok"


class TestSuggestion:
    def test_the_majority_wording_is_suggested(self, run_check):
        rows = [("status", "Trang thai ban ghi", f"t{i}") for i in range(9)]
        rows.append(("status", "Trang thai giao hang", "t9"))
        _, groups, _ = run_check(rows)
        assert groups["status"]["canonical"] == "Trang thai ban ghi"
        assert groups["status"]["canonical_source"] == "majority"

    def test_a_blank_majority_does_not_win(self, run_check):
        rows = [("code", "", f"t{i}") for i in range(9)]
        rows.append(("code", "Ma tham chieu", "t9"))
        _, groups, _ = run_check(rows)
        assert groups["code"]["canonical"] == "Ma tham chieu"


class TestGlossary:
    def _config(self):
        cfg = Config()
        cfg.glossary = {"customer_id": "Ma dinh danh duy nhat cua khach hang."}
        return cfg

    def test_matching_the_glossary_is_ok(self, run_check):
        _, groups, _ = run_check([
            ("customer_id", "Ma dinh danh duy nhat cua khach hang.", "a"),
            ("customer_id", "MA DINH DANH DUY NHAT CUA KHACH HANG", "b"),
        ], self._config())
        assert groups["customer_id"]["status"] == "ok"

    def test_unanimous_but_wrong_still_fails(self, run_check):
        """Agreement is not enough when a glossary says otherwise."""
        _, groups, _ = run_check([
            ("customer_id", "Ma KH", "a"),
            ("customer_id", "Ma KH", "b"),
        ], self._config())
        group = groups["customer_id"]
        assert group["status"] == "glossary_mismatch"
        assert group["canonical"] == "Ma dinh danh duy nhat cua khach hang."
        assert group["canonical_source"] == "glossary"


class TestScope:
    def _rows(self):
        return [
            ("amount", "Tong tien VND", "orders", "mysql", "sales", "raw"),
            ("amount", "Tong tien USD", "invoices", "snowflake", "finance", "raw"),
        ]

    def test_global_scope_sees_the_clash(self, run_check):
        _, groups, _ = run_check(self._rows())
        assert groups["amount"]["status"] == "conflict_semantic"

    def test_service_scope_keeps_them_apart(self, run_check):
        cfg = Config()
        cfg.scope = "service"
        cfg.min_occurrences = 1
        summary, groups, store = run_check(self._rows(), cfg)
        statuses = [g["status"] for g in store.iter_groups(order="name")]
        assert statuses == ["ok", "ok"]
        assert summary.groups == 2


class TestFilters:
    def test_ignored_columns_never_reach_the_store(self, run_check):
        cfg = Config()
        cfg.ignore_columns = ["id", "*_at"]
        _, groups, _ = run_check([
            ("id", "A", "a"), ("id", "B", "b"),
            ("created_at", "A", "a"), ("created_at", "B", "b"),
            ("customer_id", "Ma KH", "a"), ("customer_id", "Ma KH", "b"),
        ], cfg)
        assert set(groups) == {"customer_id"}

    def test_ignored_tables_are_skipped(self, run_check):
        cfg = Config()
        cfg.ignore_tables = ["*.stg_*"]
        cfg.min_occurrences = 1
        _, groups, _ = run_check([
            ("amount", "Tong tien", "orders"),
            ("amount", "Something else entirely", "stg_orders"),
        ], cfg)
        assert groups["amount"]["status"] == "ok"
        assert groups["amount"]["occurrences"] == 1

    def test_rare_names_are_ignored_by_default(self, run_check):
        _, groups, _ = run_check([("one_off", "", "a")])
        assert groups["one_off"]["status"] == "ignored"

    def test_min_occurrences_one_judges_singletons(self, run_check):
        cfg = Config()
        cfg.min_occurrences = 1
        _, groups, _ = run_check([("one_off", "", "a")], cfg)
        assert groups["one_off"]["status"] == "missing_all"


class TestSummary:
    def test_counts_add_up(self, run_check):
        summary, _, _ = run_check([
            ("a_col", "Same", "t1"), ("a_col", "Same", "t2"),
            ("b_col", "One", "t1"), ("b_col", "Completely different meaning", "t2"),
        ])
        assert summary.columns_scanned == 4
        assert summary.tables_scanned == 2
        assert summary.groups == 2
        assert summary.by_status == {"ok": 1, "conflict_semantic": 1}
        assert summary.violations == 1


class TestSimilarityThreshold:
    @pytest.mark.parametrize(
        "threshold,expected",
        [(0.99, "conflict_semantic"), (0.50, "conflict_wording")],
    )
    def test_threshold_moves_the_line(self, run_check, threshold, expected):
        cfg = Config()
        cfg.similarity_threshold = threshold
        _, groups, _ = run_check([
            ("code", "Ma tham chieu noi bo", "a"),
            ("code", "Ma tham chieu noi bo cua he thong", "b"),
        ], cfg)
        assert groups["code"]["status"] == expected
