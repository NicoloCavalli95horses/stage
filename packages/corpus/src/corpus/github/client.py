"""GitHub REST client with rate-limit handling and raw response recording.

Every successful response can be appended to a gzip JSONL file, so that a discovery run can be
re-parsed offline and the funnel reproduced without calling the API again.
"""

import gzip
import json
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

API_URL = "https://api.github.com"
API_VERSION = "2022-11-28"
USER_AGENT = "stage-corpus (research crawler)"
SECONDARY_LIMIT_WAIT_S = 60.0


class GitHubError(RuntimeError):
    pass


def resolve_token() -> str:
    """GITHUB_TOKEN from the environment, otherwise the token of the GitHub CLI."""
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        return token
    if shutil.which("gh"):
        out = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=False)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    raise GitHubError("No GitHub token: set GITHUB_TOKEN or log in with `gh auth login`.")


class RawRecorder:
    """Appends one JSON line per API response to a gzip file."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path

    def record(self, path: str, params: dict[str, Any], status: int, body: Any) -> None:
        line = {
            "fetched_at": datetime.now(UTC).isoformat(),
            "path": path,
            "params": params,
            "status": status,
            "body": body,
        }
        with gzip.open(self.path, "at", encoding="utf-8") as fh:
            fh.write(json.dumps(line, separators=(",", ":")) + "\n")


class GitHubClient:
    def __init__(
        self,
        token: str,
        *,
        recorder: RawRecorder | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
        max_retries: int = 6,
    ) -> None:
        self._http = httpx.Client(
            base_url=API_URL,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": API_VERSION,
                "User-Agent": USER_AGENT,
            },
            transport=transport,
            timeout=30.0,
        )
        self._recorder = recorder
        self._sleep = sleep
        self._clock = clock
        self._max_retries = max_retries

    def close(self) -> None:
        self._http.close()

    def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        params = params or {}
        for attempt in range(self._max_retries):
            try:
                resp = self._http.get(path, params=params)
            except httpx.TransportError:
                self._sleep(2.0**attempt)
                continue
            if self._is_rate_limited(resp):
                self._sleep(self._rate_limit_wait(resp))
                continue
            if resp.status_code >= 500:
                self._sleep(2.0**attempt)
                continue
            if resp.status_code >= 400:
                raise GitHubError(f"GET {path} -> {resp.status_code}: {resp.text[:300]}")
            body = resp.json()
            if self._recorder is not None:
                self._recorder.record(path, params, resp.status_code, body)
            self._throttle(resp)
            return body
        raise GitHubError(f"GET {path} failed after {self._max_retries} attempts")

    @staticmethod
    def _is_rate_limited(resp: httpx.Response) -> bool:
        if resp.status_code == 429:
            return True
        if resp.status_code != 403:
            return False
        return (
            resp.headers.get("x-ratelimit-remaining") == "0"
            or "retry-after" in resp.headers
            or "rate limit" in resp.text.lower()
        )

    def _rate_limit_wait(self, resp: httpx.Response) -> float:
        if "retry-after" in resp.headers:
            return float(resp.headers["retry-after"]) + 1.0
        if resp.headers.get("x-ratelimit-remaining") == "0" and "x-ratelimit-reset" in resp.headers:
            return max(float(resp.headers["x-ratelimit-reset"]) - self._clock(), 0.0) + 1.0
        return SECONDARY_LIMIT_WAIT_S

    def _throttle(self, resp: httpx.Response) -> None:
        """Wait for the window reset when the budget of the current bucket is exhausted."""
        if resp.headers.get("x-ratelimit-remaining") == "0" and "x-ratelimit-reset" in resp.headers:
            self._sleep(max(float(resp.headers["x-ratelimit-reset"]) - self._clock(), 0.0) + 1.0)
