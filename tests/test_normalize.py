import pytest

from omdq.normalize import (
    is_placeholder,
    normalize_description,
    normalize_name,
    placeholder_keys,
    split_fqn,
    split_words,
)


class TestNames:
    def test_leaf_is_taken_from_an_fqn(self):
        assert normalize_name("mysql.sales.dbo.orders.customer_id") == "customer_id"

    @pytest.mark.parametrize(
        "mode,expected",
        [("exact", "CustomerId"), ("case_insensitive", "customerid"), ("canonical", "customerid")],
    )
    def test_modes(self, mode, expected):
        assert normalize_name("CustomerId", mode) == expected

    def test_canonical_unifies_naming_styles(self):
        keys = {
            normalize_name(n, "canonical")
            for n in ("customer_id", "customerId", "CUSTOMER ID", "Customer-Id")
        }
        assert len(keys) == 1

    def test_case_insensitive_keeps_styles_apart(self):
        assert normalize_name("customer_id") != normalize_name("customerId")

    def test_quoted_segments_survive(self):
        assert split_fqn('svc.db."my.schema".tbl') == ["svc", "db", "my.schema", "tbl"]

    def test_word_splitting(self):
        assert list(split_words("totalAmountVND")) == ["total", "amount", "vnd"]


class TestDescriptions:
    def test_whitespace_and_case_collapse(self):
        a = normalize_description("  Ma  khach   hang ")
        b = normalize_description("MA KHACH HANG")
        assert a == b == "ma khach hang"

    def test_markdown_and_html_are_stripped(self):
        target = normalize_description("Ma khach hang")
        for text in ("**Ma khach hang**", "<p>Ma khach hang</p>", "_Ma khach hang_"):
            assert normalize_description(text) == target

    def test_trailing_punctuation_ignored(self):
        assert normalize_description("Ma khach hang.") == normalize_description("Ma khach hang")

    def test_smart_quotes_fold(self):
        assert normalize_description("The user’s id") == normalize_description("The user's id")

    def test_exact_mode_keeps_differences(self):
        assert normalize_description("A ", "exact") != normalize_description("A", "exact")

    def test_trimmed_mode_keeps_case(self):
        assert normalize_description("Abc", "trimmed") != normalize_description("abc", "trimmed")

    def test_blank_is_empty_key(self):
        for text in ("", "   ", None, "\n\t"):
            assert normalize_description(text) == ""

    def test_unknown_mode_rejected(self):
        with pytest.raises(ValueError):
            normalize_description("x", "fuzzy")


class TestPlaceholders:
    def test_filler_counts_as_missing(self):
        keys = placeholder_keys(["TBD", "n/a", "chua co mo ta"])
        assert is_placeholder("tbd", keys)
        assert is_placeholder("  N/A  ", keys)
        assert is_placeholder("", keys)
        assert not is_placeholder("Ma khach hang", keys)

    def test_empty_placeholders_drop_out_of_the_set(self):
        assert "" not in placeholder_keys(["-", "", "TBD"])
