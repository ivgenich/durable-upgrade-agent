from ext.width import table_width


def test_the_width_is_capped() -> None:
    assert table_width(50) <= 50


def test_the_width_is_positive() -> None:
    assert table_width() > 0
