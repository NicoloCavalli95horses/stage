import csv
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from corpus.config import FiltersConfig
from corpus.github.client import GitHubClient
from corpus.snapshot import SnapshotParams, build_snapshot
from corpus.sources.pr_titles import PRHit
from corpus.sources.repo_metadata import RepoMetadata, build_batch_query, fetch_repo_metadata
from corpus.store import Store
from stage_common.manifest import RepoRecord

REF = date(2026, 12, 22)
FILTERS = FiltersConfig.model_validate(
    {
        "version": 1,
        "title_rules": {"q_gate": {"include_all": [r"plan[-_ ]?gating"]}},
        "repo_filters": [
            {"id": "found", "type": "found"},
            {"id": "not_fork", "type": "not_fork"},
            {"id": "min_stars", "type": "min_stars", "min": 100},
        ],
    }
)


def _hit(item_id: int, repo: str, title: str, merged: bool = False) -> PRHit:
    ts = datetime(2026, 1, item_id, tzinfo=UTC)
    return PRHit(item_id, repo, item_id, title, f"https://x/{item_id}", "closed", ts,
                 ts if merged else None)  # fmt: skip


def _meta(name: str, db_id: int | None, **kw) -> RepoMetadata:
    if db_id is None:
        return RepoMetadata(queried_name=name, found=False)
    base = dict(
        queried_name=name, found=True, database_id=db_id, name_with_owner=kw.pop("nwo", name),
        url=f"https://github.com/{name}", is_fork=False, is_template=False, is_archived=False,
        is_mirror=False, is_private=False, stars=500, forks=1,
        created_at=datetime(2024, 1, 1, tzinfo=UTC), pushed_at=datetime(2026, 12, 1, tzinfo=UTC),
        owner_type="Organization", languages={"TypeScript": 10}, default_branch="main",
        head_sha="a" * 40,
    )  # fmt: skip
    base.update(kw)
    return RepoMetadata(**base)  # type: ignore[arg-type]


METAS = {
    "org/app": _meta("org/app", 1),
    "org/old-name": _meta("org/old-name", 1, nwo="org/app"),  # renamed: same repository
    "org/fork": _meta("org/fork", 2, is_fork=True),
    "org/small": _meta("org/small", 3, stars=5),
    "gone/repo": _meta("gone/repo", None),
}


def _setup(tmp_path: Path) -> tuple[Store, list[list[str]]]:
    store = Store(tmp_path / "c.duckdb")
    store.start_run("run1", "pr_title", "qsha", "v", {})
    store.add_hits(
        "run1",
        "q_gate",
        [
            _hit(1, "Org/App", "Add plan gating", merged=True),
            _hit(2, "org/app", "plan-gating for exports"),
            _hit(3, "org/old-name", "Plan gating v1", merged=True),
            _hit(4, "org/fork", "plan gating"),
            _hit(5, "org/small", "plan gating"),
            _hit(6, "gone/repo", "plan gating"),
            _hit(7, "org/noise", "plan overlays on the gating module"),
        ],
    )
    store.finish_run("run1")
    calls: list[list[str]] = []

    return store, calls


def _fetch(calls: list[list[str]]):
    def fetch(names: list[str]):
        calls.append(names)
        return [METAS[n] for n in names]

    return fetch


def _params() -> SnapshotParams:
    return SnapshotParams("snap1", "run1", REF, FILTERS, "fsha", "v")


def test_snapshot_funnel_manifest_and_outputs(tmp_path: Path) -> None:
    store, calls = _setup(tmp_path)
    funnel = build_snapshot(
        store, _fetch(calls), _params(), tmp_path / "results", log=lambda _: None
    )

    assert [(s.step_id, s.remaining) for s in funnel] == [
        ("pr_hits", 7),
        ("title_filter", 6),
        ("candidate_repos", 5),  # org/noise never fetched
        ("found", 4),
        ("dedupe_renamed", 3),
        ("not_fork", 2),
        ("min_stars", 1),
    ]
    assert calls == [sorted(METAS)]

    out = tmp_path / "results" / "snap1"
    (line,) = (out / "manifest.jsonl").read_text().splitlines()
    rec = RepoRecord.model_validate_json(line)
    assert rec.ref.full_name == "org/app" and rec.ref.platform_id == 1
    (disc,) = rec.discovered_by
    assert (disc.query_id, disc.pr_count, disc.merged_count) == ("q_gate", 3, 2)
    assert disc.evidence == "https://x/1"  # earliest passing PR, across old and new names
    assert rec.metadata.pushed_at.utcoffset() == timedelta(0)

    excluded = {
        r["queried_name"]: r["excluded_by"] for r in csv.DictReader((out / "excluded.csv").open())
    }
    assert excluded == {
        "gone/repo": "found",
        "org/old-name": "dedupe_renamed",
        "org/fork": "not_fork",
        "org/small": "min_stars",
    }
    meta = json.loads((out / "snapshot.json").read_text())
    assert meta["eligible_repositories"] == 1 and meta["queries_sha256"] == "qsha"
    assert (out / "manifest.schema.json").exists()


def test_rebuild_reuses_cached_metadata(tmp_path: Path) -> None:
    store, calls = _setup(tmp_path)
    for _ in range(2):
        build_snapshot(store, _fetch(calls), _params(), tmp_path / "r", log=lambda _: None)
    assert len(calls) == 1


def test_graphql_batches_and_not_found(tmp_path: Path) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        query = json.loads(request.content)["query"]
        seen.append(query)
        n = query.count(": repository(")
        data: dict[str, Any] = {f"r{i}": {"databaseId": i} for i in range(n)}
        data["r0"] = None
        node = {
            "databaseId": 7, "nameWithOwner": "a/b", "url": "u", "isFork": False,
            "isTemplate": False, "isArchived": False, "isMirror": False, "isPrivate": False,
            "stargazerCount": 3, "forkCount": 0, "createdAt": "2024-01-01T00:00:00Z",
            "pushedAt": None, "languages": {"edges": [{"size": 5, "node": {"name": "Go"}}]},
        }  # fmt: skip
        for i in range(1, n):
            data[f"r{i}"] = node
        errors = [{"type": "NOT_FOUND", "path": ["r0"]}]
        return httpx.Response(200, json={"data": data, "errors": errors})

    client = GitHubClient("t", transport=httpx.MockTransport(handler), sleep=lambda _: None)
    names = [f"o/r{i}" for i in range(150)]
    metas = list(fetch_repo_metadata(client, names, batch_size=100))
    assert len(seen) == 2  # 100 + 50
    assert [m.queried_name for m in metas] == names
    assert not metas[0].found and metas[1].found and metas[1].languages == {"Go": 5}
    assert not metas[100].found  # r0 of the second batch


def test_batch_query_escapes_names() -> None:
    q = build_batch_query(['we"ird/na\\me'])
    assert 'owner: "we\\"ird"' in q and 'name: "na\\\\me"' in q


def test_failing_graphql_batch_is_split_until_it_succeeds() -> None:
    sizes: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        n = json.loads(request.content)["query"].count(": repository(")
        sizes.append(n)
        if n > 2:
            return httpx.Response(502)
        return httpx.Response(200, json={"data": {f"r{i}": None for i in range(n)}})

    client = GitHubClient("t", transport=httpx.MockTransport(handler), sleep=lambda _: None)
    names = [f"o/r{i}" for i in range(8)]
    metas = list(fetch_repo_metadata(client, names, batch_size=8))
    assert [m.queried_name for m in metas] == names
    assert sizes == [8, 8, 4, 4, 2, 2, 4, 4, 2, 2]  # 2 attempts per size, then split
