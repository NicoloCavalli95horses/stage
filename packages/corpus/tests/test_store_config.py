from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from corpus.config import DiscoveryConfig, load_config
from corpus.sources.pr_titles import PRHit, WindowResult
from corpus.store import Store

REPO_ROOT = Path(__file__).resolve().parents[3]


def _hit(item_id: int, repo: str) -> PRHit:
    ts = datetime(2024, 1, 1, tzinfo=UTC)
    return PRHit(item_id, repo, item_id, "t", "u", "open", ts, None)


def test_store_summary_counts_hits_and_case_insensitive_repos(tmp_path: Path) -> None:
    store = Store(tmp_path / "c.duckdb")
    store.start_run("r1", "pr_title", "sha", "v", {})
    store.add_hits("r1", "q_a", [_hit(1, "Acme/App"), _hit(2, "acme/app"), _hit(3, "b/c")])
    store.add_hits("r1", "q_a", [_hit(1, "Acme/App")])  # duplicate is ignored
    store.add_hits("r1", "q_b", [_hit(1, "Acme/App")])
    store.add_window("r1", "q_a", WindowResult(date(2024, 1, 1), date(2024, 1, 1), 1500, 1000,
                                               False, True))  # fmt: skip
    store.finish_run("r1")
    assert store.summary("r1") == [("q_a", 3, 2), ("q_b", 1, 1), ("TOTAL", 4, 2)]
    assert store.truncated_windows("r1") == 1
    assert store.latest_run() == "r1"


def test_interrupted_run_can_be_resumed(tmp_path: Path) -> None:
    store = Store(tmp_path / "c.duckdb")
    store.start_run("r", "pr_title", "sha", "v", {"since": "2018-01-01", "until": "2026-12-22",
                                                  "queries": ["a", "b"]})  # fmt: skip
    w = WindowResult(date(2018, 1, 1), date(2026, 12, 22), 1, 1, False, False)
    store.add_window("r", "a", w)
    store.add_hits("r", "a", [_hit(1, "x/y")])
    store.add_window("r", "b", w)  # b failed after its first window: no hits stored
    assert store.run_info("r") == (
        "sha",
        {"since": "2018-01-01", "until": "2026-12-22", "queries": ["a", "b"]},
        False,
    )
    assert store.completed_queries("r") == {"a"}
    store.drop_query("r", "b")
    rows = store.con.execute("SELECT query_id FROM search_windows WHERE run_id = 'r'").fetchall()
    assert rows == [("a",)]
    assert store.latest_run() is None
    store.finish_run("r")
    assert store.latest_run() == "r"


def test_repository_queries_config_is_valid() -> None:
    cfg, sha = load_config(REPO_ROOT / "configs" / "queries.yaml")
    assert cfg.queries and len(sha) == 64


def test_duplicate_query_ids_are_rejected() -> None:
    q = {"id": "a", "channel": "pr_title", "terms": "x"}
    with pytest.raises(ValidationError, match="duplicate"):
        DiscoveryConfig.model_validate(
            {"version": 1, "defaults": {"since": "2020-01-01"}, "queries": [q, q]}
        )
