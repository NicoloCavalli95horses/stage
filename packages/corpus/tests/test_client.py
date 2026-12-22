import gzip
import json
from pathlib import Path

import httpx
import pytest

from corpus.github.client import GitHubClient, GitHubError, RawRecorder


def _scripted(responses: list[httpx.Response]) -> httpx.MockTransport:
    it = iter(responses)
    return httpx.MockTransport(lambda request: next(it))


def _client(responses: list[httpx.Response], sleeps: list[float], **kw) -> GitHubClient:
    return GitHubClient(
        "t", transport=_scripted(responses), sleep=sleeps.append, clock=lambda: 1000.0, **kw
    )


def test_primary_rate_limit_waits_until_reset() -> None:
    sleeps: list[float] = []
    client = _client(
        [
            httpx.Response(
                403,
                text="API rate limit exceeded",
                headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1030"},
            ),
            httpx.Response(200, json={"ok": True}),
        ],
        sleeps,
    )
    assert client.get_json("/x") == {"ok": True}
    assert sleeps == [31.0]


def test_secondary_rate_limit_honours_retry_after() -> None:
    sleeps: list[float] = []
    client = _client(
        [httpx.Response(429, headers={"retry-after": "5"}), httpx.Response(200, json={})], sleeps
    )
    client.get_json("/x")
    assert sleeps == [6.0]


def test_secondary_rate_limit_without_headers_waits_one_minute() -> None:
    sleeps: list[float] = []
    client = _client(
        [
            httpx.Response(403, text="You have exceeded a secondary rate limit"),
            httpx.Response(200, json={}),
        ],
        sleeps,
    )
    client.get_json("/x")
    assert sleeps == [60.0]


def test_exhausted_bucket_waits_after_success() -> None:
    sleeps: list[float] = []
    headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1010"}
    client = _client([httpx.Response(200, json={}, headers=headers)], sleeps)
    client.get_json("/x")
    assert sleeps == [11.0]


def test_server_errors_are_retried_then_fail() -> None:
    sleeps: list[float] = []
    client = _client([httpx.Response(502)] * 3, sleeps, max_retries=3)
    with pytest.raises(GitHubError):
        client.get_json("/x")
    assert sleeps == [1.0, 2.0, 4.0]


def test_client_errors_are_not_retried() -> None:
    client = _client([httpx.Response(422, text="Validation Failed")], [])
    with pytest.raises(GitHubError, match="422"):
        client.get_json("/x")


def test_successful_responses_are_recorded(tmp_path: Path) -> None:
    rec = RawRecorder(tmp_path / "run" / "raw.jsonl.gz")
    client = _client([httpx.Response(200, json={"a": 1})], [], recorder=rec)
    client.get_json("/search/issues", {"q": "x", "page": 1})
    with gzip.open(rec.path, "rt") as fh:
        (line,) = [json.loads(raw) for raw in fh]
    assert line["path"] == "/search/issues"
    assert line["params"] == {"q": "x", "page": 1}
    assert line["body"] == {"a": 1}
