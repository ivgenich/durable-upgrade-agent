import pytest


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "real: real DepBench cases (GitHub + npm network, ~1 GB images); opt in with DDRA_REAL_CASES=1"
    )
