"""Discovery channel `pr_title`: pull requests whose title contains feature-gating vocabulary.

GitHub search returns at most 1000 results per query. A date window whose total exceeds the cap
is split in two halves until each window fits; a single day that still exceeds the cap is
fetched up to the cap and recorded as truncated. GitHub can return fewer items than its
total_count announces; such a window keeps fetched < total_count in its record.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from corpus.github.client import GitHubClient

SEARCH_CAP = 1000
PER_PAGE = 100
MAX_PAGES = SEARCH_CAP // PER_PAGE  # GitHub answers 422 for any page past the cap


@dataclass(frozen=True)
class PRHit:
    item_id: int
    repo_full_name: str
    pr_number: int
    title: str
    html_url: str
    state: str
    created_at: datetime
    merged_at: datetime | None

    @classmethod
    def from_item(cls, item: dict[str, Any]) -> "PRHit":
        repo = item["repository_url"].split("/repos/", 1)[1]
        merged = (item.get("pull_request") or {}).get("merged_at")
        return cls(
            item_id=item["id"],
            repo_full_name=repo,
            pr_number=item["number"],
            title=item["title"],
            html_url=item["html_url"],
            state=item["state"],
            created_at=_parse_ts(item["created_at"]),
            merged_at=_parse_ts(merged) if merged else None,
        )


@dataclass(frozen=True)
class WindowResult:
    start: date
    end: date
    total_count: int
    fetched: int
    incomplete: bool
    truncated: bool


def build_query(terms: str, start: date, end: date) -> str:
    return f"is:pr in:title {terms} created:{start.isoformat()}..{end.isoformat()}"


def search_pr_titles(
    client: GitHubClient,
    terms: str,
    since: date,
    until: date,
    on_window: Callable[[WindowResult], None] | None = None,
) -> Iterator[PRHit]:
    stack = [(since, until)]
    while stack:
        start, end = stack.pop()
        q = build_query(terms, start, end)
        page = _search(client, q, 1)
        total = page["total_count"]
        if total > SEARCH_CAP and start < end:
            mid = start + (end - start) // 2
            stack.append((mid + timedelta(days=1), end))
            stack.append((start, mid))  # popped first: windows are visited in date order
            continue
        items: list[dict[str, Any]] = list(page["items"])
        incomplete = bool(page.get("incomplete_results"))
        expected = min(total, SEARCH_CAP)
        n = 1
        # total_count is an estimate and pages can come back short, so the item count alone
        # does not bound the loop: stop at the last page GitHub will serve.
        while len(items) < expected and page["items"] and n < MAX_PAGES:
            n += 1
            page = _search(client, q, n)
            items.extend(page["items"])
            incomplete |= bool(page.get("incomplete_results"))
        if on_window is not None:
            on_window(
                WindowResult(
                    start, end, total, len(items), incomplete, truncated=total > SEARCH_CAP
                )
            )
        for item in items:
            yield PRHit.from_item(item)


def _search(client: GitHubClient, q: str, page: int) -> dict[str, Any]:
    return client.get_json(
        "/search/issues",
        {"q": q, "per_page": PER_PAGE, "page": page, "sort": "created", "order": "asc"},
    )


def _parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
