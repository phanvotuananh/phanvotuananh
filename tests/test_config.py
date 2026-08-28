"""Loading and validating the rules file."""

import pytest

from omdq.config import Config, ConfigError


class TestValidation:
    @pytest.mark.parametrize(
        "field,value",
        [
            ("name_match", "fuzzy"),
            ("desc_match", "semantic"),
            ("scope", "galaxy"),
            ("similarity_threshold", 1.5),
        ],
    )
    def test_bad_values_are_rejected(self, field, value):
        cfg = Config()
        setattr(cfg, field, value)
        with pytest.raises(ConfigError):
            cfg.validate()

    def test_an_unknown_fail_on_status_is_rejected(self):
        cfg = Config()
        cfg.fail_on = ["conflict_semantic", "nonsense"]
        with pytest.raises(ConfigError, match="unknown status"):
            cfg.validate()

    def test_a_missing_config_file_is_reported(self):
        with pytest.raises(ConfigError, match="not found"):
            Config.load("/nonexistent/rules.yaml")

    def test_no_path_gives_defaults(self):
        cfg = Config.load(None)
        assert cfg.scope == "global"
        assert cfg.name_match == "case_insensitive"


class TestLoading:
    def test_yaml_round_trip(self, tmp_path):
        path = tmp_path / "rules.yaml"
        path.write_text(
            "matching:\n"
            "  name_match: canonical\n"
            "  similarity_threshold: 0.75\n"
            "scope: schema\n"
            "min_occurrences: 3\n"
            "ignore:\n"
            "  columns: ['id', '_*']\n",
            encoding="utf-8",
        )
        cfg = Config.load(str(path))
        assert cfg.name_match == "canonical"
        assert cfg.similarity_threshold == 0.75
        assert cfg.scope == "schema"
        assert cfg.min_occurrences == 3
        assert cfg.ignore_columns == ["id", "_*"]

    def test_json_config_works_too(self, tmp_path):
        path = tmp_path / "rules.json"
        path.write_text('{"scope": "service"}', encoding="utf-8")
        assert Config.load(str(path)).scope == "service"

    def test_a_glossary_file_is_pulled_in_relative_to_the_config(self, tmp_path):
        (tmp_path / "glossary.yaml").write_text("customer_id: Ma KH\n", encoding="utf-8")
        path = tmp_path / "rules.yaml"
        path.write_text("glossary_file: glossary.yaml\n", encoding="utf-8")
        assert Config.load(str(path)).glossary == {"customer_id": "Ma KH"}


class TestMatching:
    def test_ignore_globs_are_case_insensitive(self):
        cfg = Config.from_dict({"ignore": {"columns": ["ID", "*_AT"]}})
        assert cfg.is_ignored_column("id")
        assert cfg.is_ignored_column("created_at")
        assert not cfg.is_ignored_column("customer_id")

    def test_include_lists_exclude_everything_else(self):
        cfg = Config.from_dict({"include": {"services": ["mysql*"]}})
        assert not cfg.is_ignored_table("mysql_prod.db.s.t", "mysql_prod")
        assert cfg.is_ignored_table("snowflake.db.s.t", "snowflake")

    @pytest.mark.parametrize(
        "scope,expected",
        [
            ("global", ""),
            ("service", "svc"),
            ("database", "svc.db"),
            ("schema", "svc.db.sch"),
        ],
    )
    def test_scope_keys(self, scope, expected):
        cfg = Config()
        cfg.scope = scope
        assert cfg.scope_key("svc", "db", "sch") == expected

    def test_the_glossary_is_indexed_by_the_name_rule(self):
        cfg = Config.from_dict({
            "matching": {"name_match": "canonical"},
            "glossary": {"customerId": "Ma KH"},
        })
        assert cfg.glossary_index["customerid"] == "Ma KH"
