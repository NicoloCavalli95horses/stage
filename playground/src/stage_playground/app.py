"""Playground backend: a thin FastAPI layer over the same code engine 1 uses.

Nothing here has its own logic for querying or filtering: the search query is built by
`corpus.sources.pr_titles.build_query`, titles are judged by `corpus.filters.title.TitleFilter`,
repositories by `corpus.filters.repo`, metadata by `corpus.sources.repo_metadata`. What the
playground shows is therefore what the pipeline does. It never writes to `data/` or `results/`.

The GitHub token stays on the server; the app listens on 127.0.0.1 only.
"""

import csv
import json
from collections.abc import Callable, Iterator
from dataclasses import asdict
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from corpus.config import load_config, load_filters
from corpus.filters.repo import first_failing, passes
from corpus.filters.title import TitleFilter, TitleRule
from corpus.github.client import GitHubClient, GitHubError, resolve_token
from corpus.sources.pr_titles import SEARCH_CAP, build_query
from corpus.sources.repo_metadata import GRAPHQL_BATCH, RepoMetadata, build_batch_query

STATIC = Path(__file__).parent / "static"
MAX_REPOS = GRAPHQL_BATCH


def _client(request: Request) -> Iterator[GitHubClient]:
    c = request.app.state.make_client()
    try:
        yield c
    finally:
        c.close()


Client = Annotated[GitHubClient, Depends(_client)]


class SearchRequest(BaseModel):
    terms: str = Field(min_length=1)
    since: date
    until: date
    page: int = Field(default=1, ge=1, le=10)
    per_page: int = Field(default=30, ge=1, le=100)
    include_all: list[str] = Field(min_length=1)
    exclude_any: list[str] = Field(default_factory=list)


class ReposRequest(BaseModel):
    names: list[str] = Field(min_length=1, max_length=MAX_REPOS)
    reference_date: date | None = None


def create_app(
    repo_root: Path, client_factory: Callable[[], GitHubClient] | None = None
) -> FastAPI:
    app = FastAPI(title="STAGE playground", docs_url="/api/docs")
    configs = repo_root / "configs"
    results = repo_root / "results"
    app.state.make_client = client_factory or (lambda: GitHubClient(resolve_token()))

    @app.get("/api/config")
    def config() -> dict[str, Any]:
        """Current queries and filters, re-read from configs/ on every call."""
        queries, _ = load_config(configs / "queries.yaml")
        filters, _ = load_filters(configs / "filters.yaml")
        return {
            "defaults": queries.defaults.model_dump(mode="json"),
            "queries": [q.model_dump() for q in queries.queries],
            "title_rules": {k: v.model_dump() for k, v in filters.title_rules.items()},
            "repo_filters": [f.model_dump() for f in filters.repo_filters],
        }

    @app.get("/api/rate")
    def rate(gh: Client) -> dict[str, Any]:
        """Remaining API budget (this call does not consume any)."""
        body = _github(lambda: gh.get_json("/rate_limit"))
        out = {}
        for bucket in ("core", "search", "graphql"):
            r = body["resources"][bucket]
            reset = datetime.fromtimestamp(r["reset"], UTC).isoformat(timespec="seconds")
            out[bucket] = {"limit": r["limit"], "remaining": r["remaining"], "reset": reset}
        return out

    @app.post("/api/search")
    def search(req: SearchRequest, gh: Client) -> dict[str, Any]:
        """One page of GitHub PR-title search, each item judged by the given title rule."""
        rule = _rule(req.include_all, req.exclude_any)
        tf = TitleFilter({"q": rule})
        q = build_query(req.terms, req.since, req.until)
        params = {"q": q, "per_page": req.per_page, "page": req.page, "sort": "created",
                  "order": "asc"}  # fmt: skip
        body = _github(lambda: gh.get_json("/search/issues", params))
        items = []
        for it in body["items"]:
            v = tf.check("q", it["title"])
            items.append(
                {
                    "title": it["title"],
                    "repo": it["repository_url"].split("/repos/", 1)[1],
                    "url": it["html_url"],
                    "state": it["state"],
                    "merged": bool((it.get("pull_request") or {}).get("merged_at")),
                    "created_at": it["created_at"],
                    "passed": v.passed,
                    "reason": v.reason,
                    "pattern": _pattern(v.reason, rule),
                    "explanation": _explain(v.reason, rule),
                }
            )
        total = body["total_count"]
        return {
            "request": {"method": "GET", "endpoint": "/search/issues", "params": params},
            "total_count": total,
            "incomplete_results": body.get("incomplete_results", False),
            "over_cap": total > SEARCH_CAP,
            "passed": sum(i["passed"] for i in items),
            "items": items,
            "raw": body,
        }

    @app.post("/api/repos")
    def repos(req: ReposRequest, gh: Client) -> dict[str, Any]:
        """GraphQL metadata for up to 25 repositories, with every repo filter evaluated."""
        names = [n.strip().removeprefix("https://github.com/").strip("/") for n in req.names]
        names = [n for n in names if n]
        bad = [n for n in names if n.count("/") != 1]
        if bad:
            raise HTTPException(422, f"expected owner/name, got: {bad}")
        filters, _ = load_filters(configs / "filters.yaml")
        ref = req.reference_date or datetime.now(UTC).date()
        query = build_batch_query(names)
        body = _github(lambda: gh.graphql(query))
        rows = []
        for i, name in enumerate(names):
            m = RepoMetadata.from_node(name, body["data"].get(f"r{i}"))
            checks = [
                {"id": f.id, "type": f.type, "passed": passes(f, m, ref)}
                for f in filters.repo_filters
            ]
            rows.append(
                {
                    "metadata": json.loads(json.dumps(asdict(m), default=str)),
                    "checks": checks,
                    "excluded_by": first_failing(filters.repo_filters, m, ref),
                }
            )
        return {
            "request": {"method": "POST", "endpoint": "/graphql", "query": query},
            "reference_date": ref.isoformat(),
            "cost": body["data"].get("rateLimit"),
            "repos": rows,
            "raw": body,
        }

    @app.get("/api/snapshots")
    def snapshots() -> list[dict[str, Any]]:
        """Snapshots found in results/ (read-only)."""
        out = []
        for meta in sorted(results.glob("*/snapshot.json"), reverse=True):
            out.append(json.loads(meta.read_text()))
        return out

    @app.get("/api/snapshots/{snapshot_id}")
    def snapshot(snapshot_id: str) -> dict[str, Any]:
        known = {p.parent.name: p.parent for p in results.glob("*/snapshot.json")}
        if snapshot_id not in known:
            raise HTTPException(404, f"unknown snapshot {snapshot_id}")
        d = known[snapshot_id]
        manifest = [json.loads(line) for line in (d / "manifest.jsonl").read_text().splitlines()]
        excluded = _csv(d / "excluded.csv")
        by_filter: dict[str, int] = {}
        for row in excluded:
            by_filter[row["excluded_by"]] = by_filter.get(row["excluded_by"], 0) + 1
        return {
            "meta": json.loads((d / "snapshot.json").read_text()),
            "funnel": _csv(d / "funnel.csv"),
            "queries": _csv(d / "queries.csv"),
            "title_reasons": _csv(d / "title_reasons.csv"),
            "excluded_by_filter": by_filter,
            "excluded_sample": excluded[:200],
            "eligible": [
                {
                    "full_name": r["ref"]["full_name"],
                    "url": r["ref"]["url"],
                    "stars": r["metadata"]["stars"],
                    "license": r["metadata"]["license_spdx"],
                    "owner_type": r["metadata"]["owner_type"],
                    "queries": [x["query_id"] for x in r["discovered_by"]],
                    "prs": sum(x["pr_count"] or 0 for x in r["discovered_by"]),
                    "evidence": r["discovered_by"][0]["evidence"] if r["discovered_by"] else None,
                }
                for r in manifest
            ],
        }

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    return app


def _rule(include_all: list[str], exclude_any: list[str]) -> TitleRule:
    try:
        return TitleRule(include_all=include_all, exclude_any=exclude_any)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors()[0]["msg"]) from exc


def _pattern(reason: str, rule: TitleRule) -> str | None:
    """The regex that decided a rejection (None when the title passes)."""
    kind, _, idx = reason.partition(":")
    if kind == "include_missing":
        return rule.include_all[int(idx)]
    if kind == "excluded":
        return rule.exclude_any[int(idx)]
    return None


def _explain(reason: str, rule: TitleRule) -> str:
    kind, _, idx = reason.partition(":")
    if kind == "include_missing":
        return f"title does not match required pattern {rule.include_all[int(idx)]!r}"
    if kind == "excluded":
        return f"title matches exclusion pattern {rule.exclude_any[int(idx)]!r}"
    return "all required patterns match, no exclusion matches"


def _github(call: Callable[[], Any]) -> Any:
    try:
        return call()
    except GitHubError as exc:
        raise HTTPException(502, str(exc)) from exc


def _csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def main() -> None:
    import argparse

    import uvicorn

    parser = argparse.ArgumentParser(description="STAGE playground (local only)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    if not (args.repo_root / "configs" / "queries.yaml").exists():
        parser.error(f"{args.repo_root} is not the stage repository root (configs/ missing)")
    print(f"STAGE playground on http://127.0.0.1:{args.port}")
    uvicorn.run(create_app(args.repo_root.resolve()), host="127.0.0.1", port=args.port)
