"""In-memory stand-in for GitHub's /search/issues endpoint (cap, pagination, created windows)."""

import re
from datetime import date, timedelta
from typing import Any

import httpx

CAP = 1000


def make_items(per_day: dict[date, int], repo: str = "acme/app") -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for day, n in sorted(per_day.items()):
        for i in range(n):
            num = len(items) + 1
            items.append(
                {
                    "id": num,
                    "number": num,
                    "title": f"Add plan gating #{i}",
                    "html_url": f"https://github.com/{repo}/pull/{num}",
                    "repository_url": f"https://api.github.com/repos/{repo}",
                    "state": "closed",
                    "created_at": f"{day.isoformat()}T12:00:00Z",
                    "pull_request": {"merged_at": None},
                }
            )
    return items


class FakeSearch:
    def __init__(self, items: list[dict[str, Any]], page_shortfall: int = 0) -> None:
        self.items = items
        self.page_shortfall = page_shortfall  # items GitHub sometimes drops from a page
        self.calls: list[dict[str, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        self.calls.append(params)
        m = re.search(r"created:(\d{4}-\d{2}-\d{2})\.\.(\d{4}-\d{2}-\d{2})", params["q"])
        assert m, params["q"]
        lo, hi = date.fromisoformat(m[1]), date.fromisoformat(m[2])
        match = [i for i in self.items if lo <= date.fromisoformat(i["created_at"][:10]) <= hi]
        page, per_page = int(params["page"]), int(params["per_page"])
        assert page * per_page <= CAP, "GitHub returns 422 beyond the first 1000 results"
        chunk = match[(page - 1) * per_page : page * per_page]
        chunk = chunk[: max(len(chunk) - self.page_shortfall, 0)]
        return httpx.Response(
            200,
            json={"total_count": len(match), "incomplete_results": False, "items": chunk},
            headers={"x-ratelimit-remaining": "29"},
        )


def days(start: date, n: int) -> list[date]:
    return [start + timedelta(days=i) for i in range(n)]
