from csvlite import read_rows


def summarize(text: str) -> dict[str, object]:
    rows = read_rows(text)
    return {"columns": rows[0], "records": len(rows) - 1}
