from report.summary import summarize


def test_records_do_not_count_the_header():
    assert summarize("a,b\n1,2\n3,4\n\n5,6\n") == {"columns": ["a", "b"], "records": 3}
