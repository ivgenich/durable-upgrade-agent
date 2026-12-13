import pytest

from ddra.bench.stats import wilson


def test_zero_of_two_upper_bound() -> None:
    low, high = wilson(0, 2)
    assert low == 0.0
    assert high == pytest.approx(0.6576, abs=1e-4)


def test_all_of_two_lower_bound_mirrors_zero_of_two() -> None:
    low, high = wilson(2, 2)
    assert low == pytest.approx(0.3424, abs=1e-4)
    assert high == 1.0


def test_known_value_half() -> None:
    low, high = wilson(5, 10)
    assert low == pytest.approx(0.2366, abs=1e-4)
    assert high == pytest.approx(0.7634, abs=1e-4)


def test_zero_of_twenty() -> None:
    _, high = wilson(0, 20)
    assert high == pytest.approx(0.1611, abs=1e-4)


def test_n_zero_is_uninformative() -> None:
    assert wilson(0, 0) == (0.0, 1.0)


@pytest.mark.parametrize(("k", "n"), [(-1, 2), (3, 2), (0, -1)])
def test_rejects_impossible_counts(k: int, n: int) -> None:
    with pytest.raises(ValueError, match="successes"):
        wilson(k, n)
