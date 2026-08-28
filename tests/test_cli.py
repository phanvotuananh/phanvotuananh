"""End-to-end runs through the command line, including exit codes."""

import csv
import json
import os

import pytest

from omdq.cli import main


@pytest.fixture
def export(tmp_path, table_entity):
    """A small catalogue with one clean name and one conflicting name."""
    tables = [
        table_entity("orders", [
            ("customer_id", "Ma khach hang"),
            ("channel", "Kenh ban hang phat sinh giao dich"),
        ]),
        table_entity("tickets", [
            ("customer_id", "Ma khach hang"),
            ("channel", "Kenh cham soc khach hang xu ly yeu cau"),
        ]),
    ]
    path = tmp_path / "export.json"
    path.write_text(json.dumps({"data": tables}, ensure_ascii=False), encoding="utf-8")
    return str(path)


class TestExitCodes:
    def test_conflicts_exit_one(self, export, capsys):
        assert main(["scan", "-f", export, "-q"]) == 1

    def test_a_clean_catalogue_exits_zero(self, tmp_path, table_entity, capsys):
        tables = [
            table_entity("orders", [("customer_id", "Ma khach hang")]),
            table_entity("payments", [("customer_id", "Ma khach hang")]),
        ]
        path = tmp_path / "clean.json"
        path.write_text(json.dumps(tables, ensure_ascii=False), encoding="utf-8")
        assert main(["scan", "-f", str(path), "-q"]) == 0

    def test_fail_on_narrows_what_counts(self, export, capsys):
        """Only wording conflicts should fail, and there are none here."""
        assert main(["scan", "-f", export, "-q", "--fail-on", "conflict_wording"]) == 0

    def test_no_source_is_an_error(self, capsys):
        assert main(["scan", "-q"]) == 2
        assert "--file" in capsys.readouterr().err

    def test_a_missing_file_is_an_error(self, capsys):
        assert main(["scan", "-f", "/nonexistent/x.json", "-q"]) == 2

    def test_an_empty_scan_is_an_error(self, tmp_path, capsys):
        path = tmp_path / "empty.json"
        path.write_text("[]", encoding="utf-8")
        assert main(["scan", "-f", str(path), "-q"]) == 2
        assert "No columns found" in capsys.readouterr().err


class TestReports:
    def test_every_format_is_written(self, export, tmp_path, capsys):
        out = tmp_path / "out"
        main(["scan", "-f", export, "-q", "-o", str(out)])
        names = sorted(os.listdir(out))
        assert names == ["report.csv", "report.html", "report.json", "report.md"]

    def test_the_json_report_is_valid_and_complete(self, export, tmp_path, capsys):
        out = tmp_path / "out"
        main(["scan", "-f", export, "-q", "-o", str(out)])
        data = json.loads((out / "report.json").read_text(encoding="utf-8"))
        assert data["summary"]["columns_scanned"] == 4
        assert data["summary"]["tables_scanned"] == 2
        assert data["summary"]["violations"] == 1
        assert [g["column_name"] for g in data["groups"]] == ["channel"]

    def test_the_html_report_stands_alone(self, export, tmp_path, capsys):
        out = tmp_path / "out"
        main(["scan", "-f", export, "-q", "-o", str(out), "--format", "html"])
        html = (out / "report.html").read_text(encoding="utf-8")
        assert "<title>" in html and "channel" in html
        assert "http://" not in html.split("</style>")[0]  # no external assets

    def test_the_fix_csv_lists_columns_to_change(self, export, tmp_path, capsys):
        fixes = tmp_path / "fixes.csv"
        main(["scan", "-f", export, "-q", "--fix-csv", str(fixes)])
        with open(fixes, encoding="utf-8-sig") as fh:
            rows = list(csv.DictReader(fh))
        assert len(rows) == 1
        row = rows[0]
        assert row["column_name"] == "channel"
        assert row["suggested_description"] != row["current_description"]
        assert row["table_fqn"].endswith(("orders", "tickets"))

    def test_ok_names_stay_out_of_the_reports(self, export, tmp_path, capsys):
        out = tmp_path / "out"
        main(["scan", "-f", export, "-q", "-o", str(out)])
        assert "customer_id" not in (out / "report.md").read_text(encoding="utf-8")


class TestOverrides:
    def test_ignoring_a_column_clears_the_run(self, export, capsys):
        assert main(["scan", "-f", export, "-q", "--ignore-column", "channel"]) == 0

    def test_scope_can_be_narrowed(self, export, tmp_path, capsys):
        out = tmp_path / "out"
        main(["scan", "-f", export, "-q", "-o", str(out), "--scope", "database"])
        data = json.loads((out / "report.json").read_text(encoding="utf-8"))
        assert data["summary"]["scope"] == "database"

    def test_config_file_is_applied(self, export, tmp_path, capsys):
        config = tmp_path / "rules.yaml"
        config.write_text("ignore:\n  columns:\n    - channel\n", encoding="utf-8")
        assert main(["scan", "-f", export, "-q", "-c", str(config)]) == 0

    def test_an_invalid_config_is_reported(self, export, tmp_path, capsys):
        config = tmp_path / "rules.yaml"
        config.write_text("scope: galaxy\n", encoding="utf-8")
        assert main(["scan", "-f", export, "-q", "-c", str(config)]) == 2
        assert "scope must be one of" in capsys.readouterr().err

    def test_a_glossary_overrides_local_agreement(self, tmp_path, table_entity, capsys):
        tables = [
            table_entity("a", [("customer_id", "Ma KH")]),
            table_entity("b", [("customer_id", "Ma KH")]),
        ]
        export = tmp_path / "x.json"
        export.write_text(json.dumps(tables, ensure_ascii=False), encoding="utf-8")
        glossary = tmp_path / "glossary.yaml"
        glossary.write_text("customer_id: Ma dinh danh khach hang.\n", encoding="utf-8")
        out = tmp_path / "out"
        code = main([
            "scan", "-f", str(export), "-q", "-o", str(out), "--glossary", str(glossary)
        ])
        assert code == 1
        data = json.loads((out / "report.json").read_text(encoding="utf-8"))
        assert data["groups"][0]["status"] == "glossary_mismatch"
        assert data["groups"][0]["canonical"] == "Ma dinh danh khach hang."


class TestMultipleSources:
    def test_files_are_merged_before_the_rule_runs(self, tmp_path, table_entity, capsys):
        """A name is only judged once the whole catalogue is in view."""
        first = tmp_path / "a.json"
        second = tmp_path / "b.json"
        first.write_text(
            json.dumps([table_entity("orders", [("amount", "Tong tien VND")])]),
            encoding="utf-8",
        )
        second.write_text(
            json.dumps([table_entity("invoices", [("amount", "So luong ton kho")])]),
            encoding="utf-8",
        )
        out = tmp_path / "out"
        code = main(["scan", "-f", str(first), "-f", str(second), "-q", "-o", str(out)])
        assert code == 1
        data = json.loads((out / "report.json").read_text(encoding="utf-8"))
        assert data["groups"][0]["column_name"] == "amount"
        assert len(data["summary"]["sources"]) == 2

    def test_a_glob_expands(self, tmp_path, table_entity, capsys):
        for i, desc in enumerate(["Tong tien VND", "So luong ton kho"]):
            path = tmp_path / f"part{i}.json"
            path.write_text(
                json.dumps([table_entity(f"t{i}", [("amount", desc)])]), encoding="utf-8"
            )
        assert main(["scan", "-f", str(tmp_path / "part*.json"), "-q"]) == 1


class TestOtherCommands:
    def test_init_config_writes_a_usable_file(self, tmp_path, capsys):
        path = tmp_path / "omdq.yaml"
        assert main(["init-config", str(path)]) == 0
        import yaml

        from omdq.config import Config

        Config.from_dict(yaml.safe_load(path.read_text(encoding="utf-8")))

    def test_init_config_refuses_to_clobber(self, tmp_path, capsys):
        path = tmp_path / "omdq.yaml"
        path.write_text("scope: global\n", encoding="utf-8")
        assert main(["init-config", str(path)]) == 2

    def test_sample_then_scan(self, tmp_path, capsys):
        sample = tmp_path / "sample.jsonl"
        assert main(["sample", str(sample), "--tables", "40", "--columns-per-table", "6"]) == 0
        assert main(["scan", "-f", str(sample), "-q"]) in (0, 1)
