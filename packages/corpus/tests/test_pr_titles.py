from datetime import date

import httpx

from corpus.github.client import GitHubClient
from corpus.sources.pr_titles import WindowResult, build_query, search_pr_titles

from .fake_github import FakeSearch, days, make_items


def _client(fake: FakeSearch) -> GitHubClient:
    return GitHubClient("t", transport=httpx.MockTransport(fake.handler), sleep=lambda _: None)


def test_build_query_adds_channel_qualifiers() -> None:
    q = build_query('"plan gating"', date(2024, 1, 1), date(2024, 12, 31))
    assert q == 'is:pr in:title "plan gating" created:2024-01-01..2024-12-31'


def test_small_window_is_fetched_with_pagination() -> None:
    fake = FakeSearch(make_items({d: 50 for d in days(date(2024, 1, 1), 5)}))  # 250 PRs
    windows: list[WindowResult] = []
    hits = list(
        search_pr_titles(_client(fake), "x", date(2024, 1, 1), date(2024, 1, 31), windows.append)
    )
    assert len(hits) == 250
    assert len(windows) == 1 and not windows[0].truncated
    assert [c["page"] for c in fake.calls] == ["1", "2", "3"]


def test_windows_over_cap_are_split_without_losing_or_duplicating_hits() -> None:
    fake = FakeSearch(make_items({d: 300 for d in days(date(2024, 3, 1), 10)}))  # 3000 PRs
    windows: list[WindowResult] = []
    hits = list(
        search_pr_titles(_client(fake), "x", date(2024, 1, 1), date(2024, 12, 31), windows.append)
    )
    assert len(hits) == 3000
    assert len({h.item_id for h in hits}) == 3000
    assert all(w.total_count <= 1000 for w in windows)
    assert [w.start for w in windows] == sorted(w.start for w in windows)  # date order


def test_single_day_over_cap_is_truncated_and_reported() -> None:
    fake = FakeSearch(make_items({date(2024, 5, 5): 1500}))
    windows: list[WindowResult] = []
    hits = list(
        search_pr_titles(_client(fake), "x", date(2024, 5, 1), date(2024, 5, 31), windows.append)
    )
    assert len(hits) == 1000
    assert [w for w in windows if w.truncated] == [
        WindowResult(date(2024, 5, 5), date(2024, 5, 5), 1500, 1000, False, True)
    ]


def test_short_pages_never_request_past_the_cap() -> None:
    # Regression: total_count 990 with 95-item pages used to ask for page 11 and get a 422.
    fake = FakeSearch(make_items({date(2024, 5, 5): 990}), page_shortfall=5)
    windows: list[WindowResult] = []
    hits = list(
        search_pr_titles(_client(fake), "x", date(2024, 5, 1), date(2024, 5, 31), windows.append)
    )
    assert max(int(c["page"]) for c in fake.calls) == 10
    assert len(hits) == 940  # 9 pages of 95, then 90 - 5
    assert windows == [WindowResult(date(2024, 5, 1), date(2024, 5, 31), 990, 940, False, False)]


def test_hit_parses_repo_and_merge_state() -> None:
    fake = FakeSearch(make_items({date(2024, 1, 2): 1}, repo="Org/Repo"))
    (hit,) = search_pr_titles(_client(fake), "x", date(2024, 1, 1), date(2024, 1, 3))
    assert hit.repo_full_name == "Org/Repo"
    assert hit.merged_at is None
    assert hit.created_at.isoformat() == "2024-01-02T12:00:00+00:00"
