from report.summary import summarize

DATA = "name, city\nAda, London\nAlan, Wilmslow\n"


def test_columns_come_from_the_header():
    assert summarize(DATA)["columns"] == ["name", "city"]
