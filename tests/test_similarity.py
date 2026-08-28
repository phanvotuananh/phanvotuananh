"""Telling a rewording apart from a disagreement."""

import pytest

from omdq.similarity import cluster, pairwise_bounds, similarity


class TestSimilarity:
    def test_identical_text_scores_one(self):
        assert similarity("Ma khach hang", "Ma khach hang") == 1.0

    def test_empty_input_scores_zero(self):
        assert similarity("", "Ma khach hang") == 0.0

    def test_a_qualifier_barely_moves_the_score(self):
        assert similarity("Ma khach hang", "Ma khach hang (duy nhat)") > 0.85

    def test_unrelated_meanings_score_low(self):
        assert similarity("Ma dinh danh khach hang", "Tong gia tri don hang VND") < 0.5

    def test_word_order_is_tolerated(self):
        assert similarity("tong tien don hang", "don hang tong tien") > 0.8

    def test_the_score_is_symmetric(self):
        a, b = "Ma khach hang", "Ma so khach hang trong CRM"
        assert similarity(a, b) == pytest.approx(similarity(b, a))

    def test_scores_stay_in_range(self):
        for a, b in [("a", "b"), ("", ""), ("x" * 200, "y" * 200), ("abc", "abc")]:
            assert 0.0 <= similarity(a, b) <= 1.0


class TestBounds:
    def test_a_single_text_has_no_spread(self):
        assert pairwise_bounds(["only one"]) == (1.0, 1.0)

    def test_the_worst_pair_sets_the_floor(self):
        lo, hi = pairwise_bounds(["a b c", "a b c d", "completely unrelated words"])
        assert lo < 0.5 < hi

    def test_bounds_are_ordered(self):
        lo, hi = pairwise_bounds(["one two", "one two three", "one two three four"])
        assert lo <= hi


class TestClustering:
    def test_similar_texts_land_together(self):
        texts = ["ma khach hang", "ma khach hang duy nhat", "tong tien don hang"]
        groups = cluster(texts, 0.8)
        sizes = sorted(len(g) for g in groups)
        assert sizes == [1, 2]

    def test_a_high_threshold_separates_everything(self):
        texts = ["alpha", "beta", "gamma"]
        assert len(cluster(texts, 0.99)) == 3
