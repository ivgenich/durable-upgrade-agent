"""The gate ablation, read from `results/ablation/ablation-v1.json` and its results part (`ddra-bench ablate`; CI
re-checks both against the records with `ddra-bench ablate --check`)."""

import json
from dataclasses import dataclass
from pathlib import Path

from ddra.bench.ablation.cases import Attempt, CaseLevel, case_level
from ddra.bench.ablation.datasets import GROUPS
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
class Record:
    """One line of the records part: a graded record and its accept decision under each configuration."""

    dataset: str
    file: str
    case_id: str
    label: str
    accepted: dict[str, bool | None]
    fired: tuple[str, ...]


@dataclass(frozen=True)
class Ablation:
    header: str
    results: str
    records_file: str
    tables: list[Table]
    records: list[Record]

    def group(self, name: str) -> list[Record]:
        members = next((g.members for g in GROUPS if g.name == name), None)
        if members is None:
            raise SiteSourceError(f"{self.header}: no group {name!r}")
        return [r for r in self.records if r.dataset in members]

    def dataset(self, name: str) -> list[Record]:
        rows = [r for r in self.records if r.dataset == name]
        if not rows:
            raise SiteSourceError(f"{self.records_file}: no records for {name}")
        return rows

    def row(self, dataset: str, config: str) -> Row:
        for table in self.tables:
            if table.dataset == dataset:
                return next(r for r in table.rows if r.config == config)
        raise SiteSourceError(f"{self.results}: no table for {dataset}")


def case_level_c0(records: list[Record], where: str) -> CaseLevel:
    """Per-case numbers for production (C0): the case, not the attempt, is the unit (bench.ablation.cases)."""
    if not records:
        raise SiteSourceError(f"{where}: no records")
    return case_level(Attempt(r.case_id, r.accepted.get("C0") is True, r.label == "incorrect") for r in records)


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
    if (
        not isinstance(parts, dict)
        or not isinstance(parts.get("results"), str)
        or not isinstance(parts.get("records"), str)
        or not isinstance(configs, dict)
    ):
        raise SiteSourceError(f"{HEADER}: needs 'parts.results', 'parts.records' and 'configs'")
    results = str(Path(HEADER).parent / parts["results"])
    records_file = str(Path(HEADER).parent / parts["records"])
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
    return Ablation(HEADER, results, records_file, tables, _load_records(root, records_file))


def _load_records(root: Path, rel: str) -> list[Record]:
    out = []
    for n, line in enumerate(read_text(root, rel).splitlines(), 1):
        try:
            raw = json.loads(line)
            out.append(
                Record(
                    dataset=str(raw["dataset"]),
                    file=str(raw["file"]),
                    case_id=str(raw["case_id"]),
                    label=str(raw["label"]),
                    accepted={str(k): v for k, v in dict(raw["accepted"]).items()},
                    fired=tuple(str(g) for g in raw["fired"]),
                )
            )
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            raise SiteSourceError(f"{rel}: line {n} is not a record ({exc})") from exc
    if not out:
        raise SiteSourceError(f"{rel}: no records")
    return out
