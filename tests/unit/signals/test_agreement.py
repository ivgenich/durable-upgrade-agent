import pytest

from ddra.bench.signals.agreement import case_agreement, change_set, hash_agreement, jaccard


def test_identical_patches_agree_fully_whitespace_ignored() -> None:
    a = change_set({"f.js": b"x\n"}, {"f.js": b"y  = 1\n"})
    b = change_set({"f.js": b"x\n"}, {"f.js": b"y = 1\n"})
    assert jaccard(a, b) == 1.0


def test_different_fixes_score_low() -> None:
    base = {"f.js": b"x\n"}
    a = change_set(base, {"f.js": b"one\n"})
    b = change_set(base, {"f.js": b"two\n"})
    assert jaccard(a, b) == pytest.approx(1 / 3)  # they share only the removed line


def test_case_agreement_means_and_minimum_over_pairs() -> None:
    s1, s2 = frozenset({("f", "+", "a")}), frozenset({("f", "+", "b")})
    ag = case_agreement([s1, s1, s2], [frozenset({"f"})] * 3)
    assert ag.pairs == 3
    assert ag.minimum == 0.0
    assert ag.mean == pytest.approx(1 / 3)
    assert ag.same_files


def test_one_patch_has_no_agreement() -> None:
    assert case_agreement([frozenset()], [frozenset()]).mean is None


def test_hashes_only_identical_or_unknown() -> None:
    assert hash_agreement([{"a": "1"}, {"a": "1"}]).mean == 1.0
    assert hash_agreement([{"a": "1"}, {"a": "2"}]).mean is None
