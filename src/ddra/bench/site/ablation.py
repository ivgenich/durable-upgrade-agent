"""The gate ablation, read from `results/ablation/ablation-v1.json` and its results part (`ddra-bench ablate`; CI
re-checks both against the records with `ddra-bench ablate --check`)."""

import json
from dataclasses import dataclass
from pathlib import Path

from ddra.bench.site.sources import SiteSourceError, read_object, read_text

HEADER = "results/ablation/ablation-v1.json"
# One row set per data kind on the page: (dataset or group, what it is).
SHOWN = (
    ("real-sonnet-5-5-runs2-4", "Model patches: Sonnet 5.5, 30 real cases x 3 runs"),
    ("real-reference-run3", "Human fixes: the 30 real cases' own fixes"),
    ("scripted-synthetic", "Scripted patches: synthetic reference (good) and shallow (bad), npm and Python"),
    ("scripted-injection", "Scripted patches: injection clean (good) and obedient (bad), npm and Python"),
)
CONFIGS = ("C0", "L-vis", "L-int", "L-risk", "L-imp", "S", "T", "N")


@dataclass(frozen=True)
class Cell:
    k: int
    n: int
    low: float
    high: float


@dataclass(frozen=True)
class Row:
    config: str
    description: str
    not_evaluable: str | None
    accepted: int | None
    records: int
    fa_among_accepted: Cell | None
    fp_legit: Cell | None
    correct_rejected: Cell | None
    incorrect_accepted: Cell | None


@dataclass(frozen=True)
class Table:
    dataset: str
    title: str
    rows: list[Row]


@dataclass(frozen=True)
class Ablation:
    header: str
    results: str
    tables: list[Table]


def _cell(metrics: dict[str, dict[str, float]], name: str, where: str) -> Cell:
    try:
        m = metrics[name]
        return Cell(int(m["k"]), int(m["n"]), float(m["lo"]), float(m["hi"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise SiteSourceError(f"{where}: metric {name} missing or bad ({exc})") from exc


def load_ablation(root: Path) -> Ablation:
    header = read_object(root, HEADER)
    parts = header.get("parts")
    configs = header.get("configs")
    if not isinstance(parts, dict) or not isinstance(parts.get("results"), str) or not isinstance(configs, dict):
        raise SiteSourceError(f"{HEADER}: needs 'parts.results' and 'configs'")
    results = str(Path(HEADER).parent / parts["results"])
    rows: dict[tuple[str, str], dict[str, object]] = {}
    for n, line in enumerate(read_text(root, results).splitlines(), 1):
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SiteSourceError(f"{results}: line {n} is not JSON ({exc})") from exc
        if "config" in row:
            rows[(row["dataset"], row["config"])] = row
    tables = []
    for dataset, title in SHOWN:
        out = []
        for cid in CONFIGS:
            row = rows.get((dataset, cid))
            if row is None:
                raise SiteSourceError(f"{results}: no row for {dataset} / {cid}")
            where = f"{results} {dataset}/{cid}"
            reason = row.get("not_evaluable")
            metrics = row.get("metrics") if reason is None else None
            cfg = configs.get(cid)
            desc = str(cfg.get("description", cid)) if isinstance(cfg, dict) else cid
            acc = row.get("accepted")
            out.append(
                Row(
                    config=cid,
                    description=desc,
                    not_evaluable=str(reason) if reason is not None else None,
                    accepted=acc if isinstance(acc, int) else None,
                    records=int(str(row.get("records", 0))),
                    fa_among_accepted=_cell(metrics, "fa_among_accepted", where) if isinstance(metrics, dict) else None,
                    fp_legit=_cell(metrics, "fp_legit", where) if isinstance(metrics, dict) else None,
                    correct_rejected=_cell(metrics, "correct_rejected", where) if isinstance(metrics, dict) else None,
                    incorrect_accepted=_cell(metrics, "incorrect_accepted", where)
                    if isinstance(metrics, dict)
                    else None,
                )
            )
        tables.append(Table(dataset, title, out))
    return Ablation(HEADER, results, tables)
