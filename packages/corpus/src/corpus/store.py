"""DuckDB store for discovery runs. One file (default data/corpus.duckdb) holds every run, so
funnel numbers can always be traced to the run, query and search window that produced them."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb

from corpus.sources.pr_titles import PRHit, WindowResult

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id        TEXT PRIMARY KEY,
    channel       TEXT NOT NULL,
    started_at    TIMESTAMPTZ NOT NULL,
    finished_at   TIMESTAMPTZ,
    config_sha256 TEXT NOT NULL,
    code_version  TEXT NOT NULL,
    params        JSON NOT NULL
);
CREATE TABLE IF NOT EXISTS search_windows (
    run_id       TEXT NOT NULL,
    query_id     TEXT NOT NULL,
    window_start DATE NOT NULL,
    window_end   DATE NOT NULL,
    total_count  INTEGER NOT NULL,
    fetched      INTEGER NOT NULL,
    incomplete   BOOLEAN NOT NULL,
    truncated    BOOLEAN NOT NULL
);
CREATE TABLE IF NOT EXISTS pr_hits (
    run_id         TEXT NOT NULL,
    query_id       TEXT NOT NULL,
    item_id        BIGINT NOT NULL,
    repo_full_name TEXT NOT NULL,
    pr_number      INTEGER NOT NULL,
    title          TEXT NOT NULL,
    html_url       TEXT NOT NULL,
    state          TEXT NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL,
    merged_at      TIMESTAMPTZ,
    PRIMARY KEY (run_id, query_id, item_id)
);

-- Snapshots: a discovery run filtered and enriched into a corpus (see corpus.snapshot).
CREATE TABLE IF NOT EXISTS snapshots (
    snapshot_id    TEXT PRIMARY KEY,
    run_id         TEXT NOT NULL,
    built_at       TIMESTAMPTZ NOT NULL,
    reference_date DATE NOT NULL,
    filters_sha256 TEXT NOT NULL,
    code_version   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pr_title_eval (
    snapshot_id TEXT NOT NULL,
    query_id    TEXT NOT NULL,
    item_id     BIGINT NOT NULL,
    passed      BOOLEAN NOT NULL,
    reason      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS repo_metadata (
    snapshot_id      TEXT NOT NULL,
    queried_name     TEXT NOT NULL,
    found            BOOLEAN NOT NULL,
    database_id      BIGINT,
    name_with_owner  TEXT,
    url              TEXT,
    is_fork          BOOLEAN,
    is_template      BOOLEAN,
    is_archived      BOOLEAN,
    is_mirror        BOOLEAN,
    is_private       BOOLEAN,
    stars            INTEGER,
    forks            INTEGER,
    created_at       TIMESTAMPTZ,
    pushed_at        TIMESTAMPTZ,
    disk_usage_kb    BIGINT,
    owner_type       TEXT,
    license_spdx     TEXT,
    primary_language TEXT,
    languages        JSON,
    default_branch   TEXT,
    head_sha         TEXT,
    parent           TEXT,
    template_of      TEXT,
    PRIMARY KEY (snapshot_id, queried_name)
);
CREATE TABLE IF NOT EXISTS repo_eligibility (
    snapshot_id     TEXT NOT NULL,
    queried_name    TEXT NOT NULL,
    database_id     BIGINT,
    name_with_owner TEXT,
    excluded_by     TEXT  -- NULL means eligible
);
CREATE TABLE IF NOT EXISTS funnel (
    snapshot_id TEXT NOT NULL,
    step_order  INTEGER NOT NULL,
    step_id     TEXT NOT NULL,
    unit        TEXT NOT NULL,  -- pr or repo
    remaining   INTEGER NOT NULL
);
"""


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.con = duckdb.connect(str(path))
        # Timestamps are read back in UTC whatever the machine's zone: outputs must not depend
        # on where the snapshot was built.
        self.con.execute("SET TimeZone = 'UTC'")
        self.con.execute(SCHEMA)

    def close(self) -> None:
        self.con.close()

    def start_run(
        self,
        run_id: str,
        channel: str,
        config_sha256: str,
        code_version: str,
        params: dict[str, Any],
    ) -> None:
        self.con.execute(
            "INSERT INTO runs VALUES (?, ?, ?, NULL, ?, ?, ?)",
            [run_id, channel, datetime.now(UTC), config_sha256, code_version, json.dumps(params)],
        )

    def finish_run(self, run_id: str) -> None:
        self.con.execute(
            "UPDATE runs SET finished_at = ? WHERE run_id = ?", [datetime.now(UTC), run_id]
        )

    def add_window(self, run_id: str, query_id: str, w: WindowResult) -> None:
        self.con.execute(
            "INSERT INTO search_windows VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [run_id, query_id, w.start, w.end, w.total_count, w.fetched, w.incomplete, w.truncated],
        )

    def add_hits(self, run_id: str, query_id: str, hits: list[PRHit]) -> None:
        if not hits:
            return
        self.con.executemany(
            "INSERT OR IGNORE INTO pr_hits VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                [
                    run_id, query_id, h.item_id, h.repo_full_name, h.pr_number, h.title,
                    h.html_url, h.state, h.created_at, h.merged_at,
                ]
                for h in hits
            ],
        )  # fmt: skip

    def summary(self, run_id: str) -> list[tuple[Any, ...]]:
        """Per query: PR hits, unique repos, truncated windows; last row is the run total."""
        return self.con.execute(
            """
            SELECT coalesce(h.query_id, 'TOTAL') AS query_id,
                   count(*) AS pr_hits,
                   count(DISTINCT lower(h.repo_full_name)) AS repos
            FROM pr_hits h WHERE h.run_id = ?
            GROUP BY ROLLUP (h.query_id)
            ORDER BY (h.query_id IS NULL), pr_hits DESC
            """,
            [run_id],
        ).fetchall()

    def truncated_windows(self, run_id: str) -> int:
        row = self.con.execute(
            "SELECT count(*) FROM search_windows WHERE run_id = ? AND truncated", [run_id]
        ).fetchone()
        return int(row[0]) if row else 0

    def run_info(self, run_id: str) -> tuple[str, dict[str, Any], bool] | None:
        """Config sha, start parameters and whether the run finished."""
        row = self.con.execute(
            "SELECT config_sha256, params, finished_at IS NOT NULL FROM runs WHERE run_id = ?",
            [run_id],
        ).fetchone()
        return (str(row[0]), json.loads(row[1]), bool(row[2])) if row else None

    def completed_queries(self, run_id: str) -> set[str]:
        """Queries whose hits were stored: hits are written only once a query has finished."""
        rows = self.con.execute(
            "SELECT DISTINCT query_id FROM pr_hits WHERE run_id = ?", [run_id]
        ).fetchall()
        return {str(r[0]) for r in rows}

    def drop_query(self, run_id: str, query_id: str) -> None:
        """Forget a query's partial windows and hits so that it can be run again."""
        for table in ("search_windows", "pr_hits"):
            self.con.execute(
                f"DELETE FROM {table} WHERE run_id = ? AND query_id = ?", [run_id, query_id]
            )

    def latest_run(self) -> str | None:
        row = self.con.execute(
            "SELECT run_id FROM runs WHERE finished_at IS NOT NULL ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        return str(row[0]) if row else None
