"""Repository metadata via GitHub GraphQL, 100 repositories per request (aliased fields).

A queried name may resolve to a different `nameWithOwner` (renamed or transferred repository):
identity is the numeric `databaseId`, so two queried names can collapse into one repository.
"""

import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from corpus.github.client import GitHubClient, GitHubError

BATCH = 100  # names per call of fetch_repo_metadata from the snapshot builder (resume unit)
GRAPHQL_BATCH = 25  # repositories per GraphQL request: 100 hits GitHub's ~10 s timeout (502)
GRAPHQL_RETRIES = 2  # attempts per request before splitting the batch in two

REPO_FIELDS = """
  databaseId
  nameWithOwner
  url
  isFork
  isTemplate
  isArchived
  isMirror
  isPrivate
  stargazerCount
  forkCount
  createdAt
  pushedAt
  diskUsage
  owner { __typename login }
  licenseInfo { spdxId }
  primaryLanguage { name }
  languages(first: 20, orderBy: {field: SIZE, direction: DESC}) {
    totalSize
    edges { size node { name } }
  }
  defaultBranchRef { name target { oid } }
  parent { nameWithOwner }
  templateRepository { nameWithOwner }
"""


@dataclass(frozen=True)
class RepoMetadata:
    queried_name: str
    found: bool
    database_id: int | None = None
    name_with_owner: str | None = None
    url: str | None = None
    is_fork: bool | None = None
    is_template: bool | None = None
    is_archived: bool | None = None
    is_mirror: bool | None = None
    is_private: bool | None = None
    stars: int | None = None
    forks: int | None = None
    created_at: datetime | None = None
    pushed_at: datetime | None = None
    disk_usage_kb: int | None = None
    owner_type: str | None = None
    license_spdx: str | None = None
    primary_language: str | None = None
    languages: dict[str, int] | None = None
    default_branch: str | None = None
    head_sha: str | None = None
    parent: str | None = None
    template_of: str | None = None

    @classmethod
    def from_node(cls, queried_name: str, node: dict[str, Any] | None) -> "RepoMetadata":
        if node is None:
            return cls(queried_name=queried_name, found=False)
        branch = node.get("defaultBranchRef") or {}
        langs = node.get("languages") or {"edges": []}
        return cls(
            queried_name=queried_name,
            found=True,
            database_id=node["databaseId"],
            name_with_owner=node["nameWithOwner"],
            url=node["url"],
            is_fork=node["isFork"],
            is_template=node["isTemplate"],
            is_archived=node["isArchived"],
            is_mirror=node["isMirror"],
            is_private=node["isPrivate"],
            stars=node["stargazerCount"],
            forks=node["forkCount"],
            created_at=_ts(node["createdAt"]),
            pushed_at=_ts(node["pushedAt"]) if node.get("pushedAt") else None,
            disk_usage_kb=node.get("diskUsage"),
            owner_type=(node.get("owner") or {}).get("__typename"),
            license_spdx=(node.get("licenseInfo") or {}).get("spdxId"),
            primary_language=(node.get("primaryLanguage") or {}).get("name"),
            languages={e["node"]["name"]: e["size"] for e in langs["edges"]},
            default_branch=branch.get("name"),
            head_sha=(branch.get("target") or {}).get("oid"),
            parent=(node.get("parent") or {}).get("nameWithOwner"),
            template_of=(node.get("templateRepository") or {}).get("nameWithOwner"),
        )


def build_batch_query(names: list[str]) -> str:
    parts = []
    for i, full_name in enumerate(names):
        owner, name = full_name.split("/", 1)
        parts.append(
            f"r{i}: repository(owner: {json.dumps(owner)}, name: {json.dumps(name)})"
            f" {{ ...RepoFields }}"
        )
    return (
        "query {\n  rateLimit { cost remaining resetAt }\n  "
        + "\n  ".join(parts)
        + "\n}\nfragment RepoFields on Repository {"
        + REPO_FIELDS
        + "}"
    )


def fetch_repo_metadata(
    client: GitHubClient, names: list[str], batch_size: int = GRAPHQL_BATCH
) -> Iterator[RepoMetadata]:
    """Yield one record per queried name, in input order; unknown repositories have found=False.

    A request that keeps failing (typically a 502 timeout on heavy repositories) is split in
    two halves and retried, down to single repositories.
    """
    for start in range(0, len(names), batch_size):
        yield from _fetch_adaptive(client, names[start : start + batch_size])


def _fetch_adaptive(client: GitHubClient, batch: list[str]) -> Iterator[RepoMetadata]:
    try:
        body = client.graphql(build_batch_query(batch), max_retries=GRAPHQL_RETRIES)
    except GitHubError:
        if len(batch) == 1:
            raise
        half = len(batch) // 2
        yield from _fetch_adaptive(client, batch[:half])
        yield from _fetch_adaptive(client, batch[half:])
        return
    _raise_unexpected_errors(body)
    data = body["data"]
    for i, name in enumerate(batch):
        yield RepoMetadata.from_node(name, data.get(f"r{i}"))


def _raise_unexpected_errors(body: dict[str, Any]) -> None:
    # NOT_FOUND (deleted, private, DMCA) is an expected outcome, recorded as found=False.
    unexpected = [e for e in body.get("errors") or [] if e.get("type") != "NOT_FOUND"]
    if unexpected:
        raise RuntimeError(f"unexpected GraphQL errors: {unexpected[:3]}")


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
