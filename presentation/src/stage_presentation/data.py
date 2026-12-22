"""Read a corpus snapshot written by `stage-corpus build` (results/<snapshot_id>/)."""

import csv
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class FunnelRow:
    order: int
    step: str
    unit: str
    remaining: int


@dataclass(frozen=True)
class QueryRow:
    query_id: str
    pr_hits: int
    pr_pass: int
    repos_pass: int
    repos_eligible: int

    @property
    def pass_rate(self) -> float:
        return self.pr_pass / self.pr_hits if self.pr_hits else 0.0


@dataclass(frozen=True)
class Snapshot:
    snapshot_id: str
    meta: dict[str, Any]
    funnel: list[FunnelRow]
    queries: list[QueryRow]
    manifest: list[dict[str, Any]]

    @property
    def repo_funnel(self) -> list[FunnelRow]:
        return [f for f in self.funnel if f.unit == "repo"]

    def step(self, step_id: str) -> int:
        return next(f.remaining for f in self.funnel if f.step == step_id)


def list_snapshots(results: Path) -> list[str]:
    return sorted(p.parent.name for p in results.glob("*/snapshot.json"))


def load_snapshot(results: Path, snapshot_id: str) -> Snapshot:
    d = results / snapshot_id
    if not (d / "snapshot.json").exists():
        raise FileNotFoundError(f"no snapshot {snapshot_id!r} in {results}")
    funnel = [
        FunnelRow(int(r["order"]), r["step"], r["unit"], int(r["remaining"]))
        for r in _csv(d / "funnel.csv")
    ]
    queries = [
        QueryRow(
            r["query_id"],
            int(r["pr_hits"]),
            int(r["pr_pass"]),
            int(r["repos_pass"]),
            int(r["repos_eligible"]),
        )
        for r in _csv(d / "queries.csv")
    ]
    manifest = [json.loads(x) for x in (d / "manifest.jsonl").read_text().splitlines() if x]
    meta = json.loads((d / "snapshot.json").read_text())
    return Snapshot(snapshot_id, meta, sorted(funnel, key=lambda f: f.order), queries, manifest)


def _csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))
