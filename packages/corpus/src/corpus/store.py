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
"""


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.con = duckdb.connect(str(path))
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

    def latest_run(self) -> str | None:
        row = self.con.execute(
            "SELECT run_id FROM runs ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        return str(row[0]) if row else None
