"""Corpus snapshot: discovery run -> title filter -> candidate repositories -> metadata ->
repository filters -> manifest and funnel.

Every step is recomputed from the database except metadata, which is fetched once per snapshot
and cached, so an interrupted build resumes where it stopped and a rebuild with different
filters does not call the API again. Metadata freshness is therefore the snapshot's, by design.
"""

import csv
import json
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, fields
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import duckdb

from corpus.config import FiltersConfig
from corpus.filters.repo import first_failing
from corpus.filters.title import TitleFilter
from corpus.sources.repo_metadata import BATCH, RepoMetadata
from corpus.store import Store
from stage_common.manifest import (
    MANIFEST_SCHEMA_VERSION,
    Discovery,
    Eligibility,
    Metadata,
    Platform,
    RepoRecord,
    RepoRef,
)

DEDUPE_STEP = "dedupe_renamed"
META_COLUMNS = [f.name for f in fields(RepoMetadata)]

Fetch = Callable[[list[str]], Iterable[RepoMetadata]]


@dataclass(frozen=True)
class SnapshotParams:
    snapshot_id: str
    run_id: str
    reference_date: date
    filters: FiltersConfig
    filters_sha256: str
    code_version: str


@dataclass(frozen=True)
class FunnelStep:
    order: int
    step_id: str
    unit: str
    remaining: int


def build_snapshot(
    store: Store,
    fetch: Fetch,
    p: SnapshotParams,
    out_dir: Path,
    log: Callable[[str], None] = print,
) -> list[FunnelStep]:
    con = store.con
    _register(con, p)
    _evaluate_titles(con, p)
    candidates = _candidates(con, p)
    _fetch_missing_metadata(con, p, candidates, fetch, log)
    metas = _load_metadata(con, p)
    _decide_eligibility(con, p, metas)
    funnel = _compute_funnel(con, p, len(candidates))
    write_results(con, p, metas, funnel, out_dir / p.snapshot_id)
    return funnel


# --- steps ------------------------------------------------------------------------------------


def _register(con: duckdb.DuckDBPyConnection, p: SnapshotParams) -> None:
    row = con.execute(
        "SELECT run_id FROM snapshots WHERE snapshot_id = ?", [p.snapshot_id]
    ).fetchone()
    if row is not None and row[0] != p.run_id:
        raise ValueError(f"snapshot {p.snapshot_id} already exists for run {row[0]}")
    con.execute("DELETE FROM snapshots WHERE snapshot_id = ?", [p.snapshot_id])
    con.execute(
        "INSERT INTO snapshots VALUES (?, ?, ?, ?, ?, ?)",
        [
            p.snapshot_id, p.run_id, datetime.now(UTC), p.reference_date,
            p.filters_sha256, p.code_version,
        ],
    )  # fmt: skip


def _evaluate_titles(con: duckdb.DuckDBPyConnection, p: SnapshotParams) -> None:
    hits = con.execute(
        "SELECT query_id, item_id, title FROM pr_hits WHERE run_id = ?", [p.run_id]
    ).fetchall()
    if not hits:
        raise ValueError(f"run {p.run_id} has no PR hits")
    tf = TitleFilter(p.filters.title_rules)
    missing = sorted({q for q, _, _ in hits if not tf.has_rule(q)})
    if missing:
        raise ValueError(f"no title rule for queries: {missing} (configs/filters.yaml)")
    con.execute("DELETE FROM pr_title_eval WHERE snapshot_id = ?", [p.snapshot_id])
    rows = []
    for query_id, item_id, title in hits:
        v = tf.check(query_id, title)
        rows.append([p.snapshot_id, query_id, item_id, v.passed, v.reason])
    con.executemany("INSERT INTO pr_title_eval VALUES (?, ?, ?, ?, ?)", rows)


_PASSING_HITS = """
    FROM pr_hits h
    JOIN pr_title_eval e
      ON e.snapshot_id = $snapshot AND e.query_id = h.query_id AND e.item_id = h.item_id
    WHERE h.run_id = $run AND e.passed
"""


def _candidates(con: duckdb.DuckDBPyConnection, p: SnapshotParams) -> list[str]:
    rows = _q(
        con,
        f"SELECT DISTINCT lower(h.repo_full_name) {_PASSING_HITS} ORDER BY 1",
        {"snapshot": p.snapshot_id, "run": p.run_id},
    ).fetchall()
    return [r[0] for r in rows]


def _fetch_missing_metadata(
    con: duckdb.DuckDBPyConnection,
    p: SnapshotParams,
    candidates: list[str],
    fetch: Fetch,
    log: Callable[[str], None],
) -> None:
    have = {
        r[0]
        for r in con.execute(
            "SELECT queried_name FROM repo_metadata WHERE snapshot_id = ?", [p.snapshot_id]
        ).fetchall()
    }
    missing = [c for c in candidates if c not in have]
    log(f"metadata: {len(have)} cached, {len(missing)} to fetch")
    placeholders = ", ".join("?" * (len(META_COLUMNS) + 1))
    for start in range(0, len(missing), BATCH):
        batch = missing[start : start + BATCH]
        rows = []
        for m in fetch(batch):
            d = asdict(m)
            d["languages"] = json.dumps(d["languages"]) if d["languages"] is not None else None
            rows.append([p.snapshot_id, *(d[c] for c in META_COLUMNS)])
        con.executemany(f"INSERT INTO repo_metadata VALUES ({placeholders})", rows)
        log(f"metadata: {min(start + BATCH, len(missing))}/{len(missing)}")


def _load_metadata(con: duckdb.DuckDBPyConnection, p: SnapshotParams) -> dict[str, RepoMetadata]:
    cols = ", ".join(META_COLUMNS)
    out: dict[str, RepoMetadata] = {}
    for row in con.execute(
        f"SELECT {cols} FROM repo_metadata WHERE snapshot_id = ?", [p.snapshot_id]
    ).fetchall():
        d = dict(zip(META_COLUMNS, row, strict=True))
        d["languages"] = json.loads(d["languages"]) if d["languages"] is not None else None
        out[d["queried_name"]] = RepoMetadata(**d)
    return out


def _decide_eligibility(
    con: duckdb.DuckDBPyConnection, p: SnapshotParams, metas: dict[str, RepoMetadata]
) -> None:
    first, rest = p.filters.repo_filters[:1], p.filters.repo_filters[1:]

    def canonical_first(name: str) -> tuple[bool, str]:
        m = metas[name]
        return (name != (m.name_with_owner or "").lower(), name)

    seen: set[int] = set()
    rows = []
    for name in sorted(metas, key=canonical_first):
        m = metas[name]
        reason = first_failing(first, m, p.reference_date)
        if reason is None and m.database_id in seen:
            reason = DEDUPE_STEP
        elif reason is None:
            assert m.database_id is not None
            seen.add(m.database_id)
            reason = first_failing(rest, m, p.reference_date)
        rows.append([p.snapshot_id, name, m.database_id, m.name_with_owner, reason])
    con.execute("DELETE FROM repo_eligibility WHERE snapshot_id = ?", [p.snapshot_id])
    if rows:
        con.executemany("INSERT INTO repo_eligibility VALUES (?, ?, ?, ?, ?)", rows)


def _compute_funnel(
    con: duckdb.DuckDBPyConnection, p: SnapshotParams, n_candidates: int
) -> list[FunnelStep]:
    q = {"snapshot": p.snapshot_id, "run": p.run_id}
    pr_hits = _scalar(con, "SELECT count(DISTINCT item_id) FROM pr_hits WHERE run_id = $run", q)
    pr_pass = _scalar(con, f"SELECT count(DISTINCT h.item_id) {_PASSING_HITS}", q)
    excluded: dict[str, int] = {
        str(step): int(n)
        for step, n in con.execute(
            "SELECT excluded_by, count(*) FROM repo_eligibility "
            "WHERE snapshot_id = ? AND excluded_by IS NOT NULL GROUP BY 1",
            [p.snapshot_id],
        ).fetchall()
    }
    filter_ids = [f.id for f in p.filters.repo_filters]
    steps = [FunnelStep(0, "pr_hits", "pr", pr_hits), FunnelStep(1, "title_filter", "pr", pr_pass)]
    steps.append(FunnelStep(2, "candidate_repos", "repo", n_candidates))
    remaining = n_candidates
    for i, step_id in enumerate([filter_ids[0], DEDUPE_STEP, *filter_ids[1:]], start=3):
        remaining -= excluded.get(step_id, 0)
        steps.append(FunnelStep(i, step_id, "repo", remaining))
    con.execute("DELETE FROM funnel WHERE snapshot_id = ?", [p.snapshot_id])
    con.executemany(
        "INSERT INTO funnel VALUES (?, ?, ?, ?, ?)",
        [[p.snapshot_id, s.order, s.step_id, s.unit, s.remaining] for s in steps],
    )
    return steps


# --- outputs ----------------------------------------------------------------------------------


def write_results(
    con: duckdb.DuckDBPyConnection,
    p: SnapshotParams,
    metas: dict[str, RepoMetadata],
    funnel: list[FunnelStep],
    out: Path,
) -> None:
    out.mkdir(parents=True, exist_ok=True)
    q = {"snapshot": p.snapshot_id, "run": p.run_id}

    _write_csv(
        out / "funnel.csv",
        ["order", "step", "unit", "remaining"],
        [[s.order, s.step_id, s.unit, s.remaining] for s in funnel],
    )
    _write_csv(out / "queries.csv", *_per_query(con, q))
    _write_csv(out / "title_reasons.csv", *_title_reasons(con, p))

    eligible = con.execute(
        "SELECT queried_name, database_id FROM repo_eligibility "
        "WHERE snapshot_id = ? AND excluded_by IS NULL",
        [p.snapshot_id],
    ).fetchall()
    discoveries = _discoveries(con, q)
    records = [
        _record(metas[name], discoveries.get(db_id, []))
        for name, db_id in eligible
    ]  # fmt: skip
    records.sort(key=lambda r: (-r.metadata.stars, r.ref.full_name.lower()))
    with (out / "manifest.jsonl").open("w", encoding="utf-8") as fh:
        for r in records:
            fh.write(r.model_dump_json() + "\n")
    (out / "manifest.schema.json").write_text(
        json.dumps(RepoRecord.model_json_schema(), indent=2) + "\n", encoding="utf-8"
    )

    excluded = con.execute(
        "SELECT e.queried_name, e.name_with_owner, m.stars, m.primary_language, e.excluded_by "
        "FROM repo_eligibility e JOIN repo_metadata m USING (snapshot_id, queried_name) "
        "WHERE e.snapshot_id = ? AND e.excluded_by IS NOT NULL "
        "ORDER BY e.excluded_by, m.stars DESC NULLS LAST, e.queried_name",
        [p.snapshot_id],
    ).fetchall()
    _write_csv(
        out / "excluded.csv",
        ["queried_name", "name_with_owner", "stars", "primary_language", "excluded_by"],
        excluded,
    )

    queries_sha = _scalar(con, "SELECT config_sha256 FROM runs WHERE run_id = $run", q)
    meta = {
        "snapshot_id": p.snapshot_id,
        "discovery_run_id": p.run_id,
        "reference_date": p.reference_date.isoformat(),
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "queries_sha256": queries_sha,
        "filters_sha256": p.filters_sha256,
        "code_version": p.code_version,
        "manifest_schema_version": MANIFEST_SCHEMA_VERSION,
        "eligible_repositories": len(records),
    }
    (out / "snapshot.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")


def _per_query(con: duckdb.DuckDBPyConnection, q: dict[str, Any]) -> tuple[list[str], list[Any]]:
    header = ["query_id", "pr_hits", "pr_pass", "repos_pass", "repos_eligible"]
    rows = _q(
        con,
        """
        SELECT h.query_id,
               count(DISTINCT h.item_id),
               count(DISTINCT h.item_id) FILTER (WHERE e.passed),
               count(DISTINCT lower(h.repo_full_name)) FILTER (WHERE e.passed),
               count(DISTINCT el.database_id) FILTER (WHERE e.passed AND el.excluded_by IS NULL)
        FROM pr_hits h
        JOIN pr_title_eval e
          ON e.snapshot_id = $snapshot AND e.query_id = h.query_id AND e.item_id = h.item_id
        LEFT JOIN repo_eligibility el
          ON el.snapshot_id = $snapshot AND el.queried_name = lower(h.repo_full_name)
        WHERE h.run_id = $run
        GROUP BY 1 ORDER BY 1
        """,
        q,
    ).fetchall()
    return header, rows


def _title_reasons(
    con: duckdb.DuckDBPyConnection, p: SnapshotParams
) -> tuple[list[str], list[Any]]:
    rows = con.execute(
        "SELECT query_id, reason, count(*) FROM pr_title_eval WHERE snapshot_id = ? "
        "GROUP BY 1, 2 ORDER BY 1, 2",
        [p.snapshot_id],
    ).fetchall()
    return ["query_id", "reason", "prs"], rows


def _discoveries(con: duckdb.DuckDBPyConnection, q: dict[str, Any]) -> dict[int, list[Discovery]]:
    rows = _q(
        con,
        """
        SELECT el.database_id, h.query_id,
               min_by(h.html_url, h.created_at),
               count(DISTINCT h.item_id),
               count(DISTINCT h.item_id) FILTER (WHERE h.merged_at IS NOT NULL)
        FROM pr_hits h
        JOIN pr_title_eval e
          ON e.snapshot_id = $snapshot AND e.query_id = h.query_id AND e.item_id = h.item_id
        JOIN repo_eligibility el
          ON el.snapshot_id = $snapshot AND el.queried_name = lower(h.repo_full_name)
        WHERE h.run_id = $run AND e.passed AND el.database_id IS NOT NULL
        GROUP BY 1, 2 ORDER BY 1, 2
        """,
        q,
    ).fetchall()
    out: dict[int, list[Discovery]] = {}
    for db_id, query_id, evidence, prs, merged in rows:
        out.setdefault(db_id, []).append(
            Discovery(
                channel="pr_title",
                query_id=query_id,
                evidence=evidence,
                pr_count=prs,
                merged_count=merged,
            )
        )
    return out


def _record(m: RepoMetadata, discovered_by: list[Discovery]) -> RepoRecord:
    assert m.found and m.database_id and m.name_with_owner and m.url and m.head_sha
    assert m.created_at and m.pushed_at and m.default_branch
    return RepoRecord(
        ref=RepoRef(
            platform=Platform.GITHUB,
            platform_id=m.database_id,
            full_name=m.name_with_owner,
            url=m.url,
            default_branch=m.default_branch,
            commit_sha=m.head_sha,
        ),
        discovered_by=discovered_by,
        metadata=Metadata(
            stars=m.stars or 0,
            is_fork=bool(m.is_fork),
            is_template=bool(m.is_template),
            is_archived=bool(m.is_archived),
            license_spdx=m.license_spdx,
            pushed_at=m.pushed_at,
            created_at=m.created_at,
            languages=m.languages or {},
            owner_type=m.owner_type,
            generated_from_template=m.template_of,
        ),
        eligibility=Eligibility(eligible=True),
    )


def _q(con: duckdb.DuckDBPyConnection, sql: str, params: Any) -> duckdb.DuckDBPyConnection:
    """Execute; for named parameters pass only those the SQL uses (DuckDB rejects extras)."""
    if isinstance(params, dict):
        params = {k: v for k, v in params.items() if f"${k}" in sql}
    return con.execute(sql, params)


def _scalar(con: duckdb.DuckDBPyConnection, sql: str, params: Any) -> Any:
    row = _q(con, sql, params).fetchone()
    return row[0] if row else None


def _write_csv(path: Path, header: list[str], rows: Iterable[Iterable[Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)
