import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from stage_playground.app import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]


class FakeGitHub:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        self.calls.append((path, params))
        if path == "/rate_limit":
            r = {"limit": 30, "remaining": 29, "reset": 1_800_000_000}
            return {"resources": {"core": r, "search": r, "graphql": r}}
        return {
            "total_count": 1500,
            "incomplete_results": False,
            "items": [
                _item(1, "Add plan gating for exports", "acme/app"),
                _item(2, "plan overlays on the gating module", "x/y"),
            ],
        }

    def graphql(self, query: str, variables: Any = None, max_retries: Any = None) -> Any:
        self.calls.append(("/graphql", query))
        node = {
            "databaseId": 1, "nameWithOwner": "acme/app", "url": "https://github.com/acme/app",
            "isFork": False, "isTemplate": False, "isArchived": False, "isMirror": False,
            "isPrivate": False, "stargazerCount": 50, "forkCount": 0,
            "createdAt": "2024-01-01T00:00:00Z", "pushedAt": "2026-12-01T00:00:00Z",
            "languages": {"edges": [{"size": 10, "node": {"name": "TypeScript"}}]},
            "defaultBranchRef": {"name": "main", "target": {"oid": "a" * 40}},
        }  # fmt: skip
        return {"data": {"rateLimit": {"cost": 1}, "r0": node, "r1": None}}

    def close(self) -> None:
        pass


def _item(n: int, title: str, repo: str) -> dict[str, Any]:
    return {
        "id": n, "number": n, "title": title, "html_url": f"https://github.com/{repo}/pull/{n}",
        "repository_url": f"https://api.github.com/repos/{repo}", "state": "closed",
        "created_at": "2026-01-01T00:00:00Z", "pull_request": {"merged_at": None},
    }  # fmt: skip


@pytest.fixture
def gh() -> FakeGitHub:
    return FakeGitHub()


@pytest.fixture
def client(gh: FakeGitHub, tmp_path: Path) -> TestClient:
    shutil.copytree(REPO_ROOT / "configs", tmp_path / "configs")
    return TestClient(create_app(tmp_path, client_factory=lambda: gh))  # type: ignore[arg-type]


def test_index_and_config(client: TestClient) -> None:
    assert "STAGE playground" in client.get("/").text
    cfg = client.get("/api/config").json()
    assert cfg["queries"] and "pr_plan_gating" in cfg["title_rules"]


def test_search_uses_pipeline_query_and_title_rule(client: TestClient, gh: FakeGitHub) -> None:
    r = client.post(
        "/api/search",
        json={
            "terms": '"plan gating"', "since": "2026-01-01", "until": "2026-06-30",
            "include_all": [r"\bplan[-_ ]?gating\b"],
        },
    ).json()  # fmt: skip
    assert (
        r["request"]["params"]["q"] == 'is:pr in:title "plan gating" created:2026-01-01..2026-06-30'
    )
    assert [i["passed"] for i in r["items"]] == [True, False]
    assert r["items"][1]["reason"] == "include_missing:0"
    assert r["items"][1]["pattern"] == r"\bplan[-_ ]?gating\b"
    assert r["items"][0]["pattern"] is None
    assert r["over_cap"] and r["passed"] == 1


def test_invalid_regex_is_a_422(client: TestClient) -> None:
    r = client.post(
        "/api/search",
        json={"terms": "x", "since": "2026-01-01", "until": "2026-01-02", "include_all": ["(bad"]},
    )
    assert r.status_code == 422 and "invalid regex" in r.json()["detail"]


def test_repos_evaluates_every_filter(client: TestClient) -> None:
    r = client.post(
        "/api/repos",
        json={
            "names": ["https://github.com/acme/app", "gone/repo"],
            "reference_date": "2026-12-22",
        },
    ).json()
    app_row, gone_row = r["repos"]
    failed = [c["id"] for c in app_row["checks"] if not c["passed"]]
    assert failed == ["min_stars"] and app_row["excluded_by"] == "min_stars"
    assert gone_row["excluded_by"] == "found"


def test_repos_rejects_malformed_names(client: TestClient) -> None:
    assert client.post("/api/repos", json={"names": ["no-slash"]}).status_code == 422


def test_rate(client: TestClient) -> None:
    assert client.get("/api/rate").json()["search"]["remaining"] == 29


def test_snapshots_read_results_and_reject_unknown_ids(client: TestClient, tmp_path: Path) -> None:
    d = tmp_path / "results" / "snap1"
    d.mkdir(parents=True)
    (d / "snapshot.json").write_text(
        json.dumps({"snapshot_id": "snap1", "eligible_repositories": 0})
    )
    (d / "manifest.jsonl").write_text("")
    (d / "funnel.csv").write_text("order,step,unit,remaining\n0,pr_hits,pr,5\n")
    assert [s["snapshot_id"] for s in client.get("/api/snapshots").json()] == ["snap1"]
    assert client.get("/api/snapshots/snap1").json()["funnel"][0]["remaining"] == "5"
    assert client.get("/api/snapshots/..%2Fconfigs").status_code == 404


def test_ui_languages_have_the_same_keys() -> None:
    import re

    src = (REPO_ROOT / "playground/src/stage_playground/static/i18n.js").read_text()
    blocks = re.split(r"^  (en|it|fr): \{$", src, flags=re.M)[1:]
    keys = {
        lang: set(re.findall(r"^    (\w+):", body, flags=re.M))
        for lang, body in zip(blocks[::2], blocks[1::2], strict=True)
    }
    assert set(keys) == {"en", "it", "fr"}
    assert keys["en"] and keys["en"] == keys["it"] == keys["fr"]
