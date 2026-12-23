"""The quantile rule of ddra_run_duration_seconds_24h (app/run_metrics.py)."""

import pytest

from ddra.app.run_metrics import nearest_rank


@pytest.mark.parametrize(
    ("values", "q", "want"),
    [
        ([7.0], 0.5, 7.0),
        ([7.0], 1.0, 7.0),
        ([1.0, 2.0], 0.5, 1.0),
        ([1.0, 2.0], 0.9, 2.0),
        ([float(n) for n in range(1, 11)], 0.5, 5.0),
        ([float(n) for n in range(1, 11)], 0.9, 9.0),
        ([float(n) for n in range(1, 11)], 1.0, 10.0),
    ],
)
def test_a_quantile_is_one_of_the_values(values: list[float], q: float, want: float) -> None:
    assert nearest_rank(values, q) == want
