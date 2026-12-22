"""PR-level title filter (funnel stage A).

GitHub search ignores phrase quotes in practice (any title containing all words matches), so each
query has local rules: every `include_all` regex must match, no `exclude_any` regex may match.
Matching is case-insensitive. The outcome records which rule decided, so each rule can be
measured on its own.
"""

import re
from dataclasses import dataclass

from pydantic import BaseModel, Field, field_validator

PASS = "pass"
NO_INCLUDE = "include_missing"
EXCLUDED = "excluded"


class TitleRule(BaseModel):
    include_all: list[str] = Field(min_length=1)
    exclude_any: list[str] = Field(default_factory=list)

    @field_validator("include_all", "exclude_any")
    @classmethod
    def _compiles(cls, patterns: list[str]) -> list[str]:
        for p in patterns:
            try:
                re.compile(p)
            except re.error as exc:
                raise ValueError(f"invalid regex {p!r}: {exc}") from exc
        return patterns


@dataclass(frozen=True)
class TitleVerdict:
    passed: bool
    reason: str  # PASS, NO_INCLUDE:<i> or EXCLUDED:<i>


class TitleFilter:
    def __init__(self, rules: dict[str, TitleRule]) -> None:
        self._rules = {
            qid: (
                [re.compile(p, re.IGNORECASE) for p in r.include_all],
                [re.compile(p, re.IGNORECASE) for p in r.exclude_any],
            )
            for qid, r in rules.items()
        }

    def has_rule(self, query_id: str) -> bool:
        return query_id in self._rules

    def check(self, query_id: str, title: str) -> TitleVerdict:
        include, exclude = self._rules[query_id]
        for i, rx in enumerate(include):
            if not rx.search(title):
                return TitleVerdict(False, f"{NO_INCLUDE}:{i}")
        for i, rx in enumerate(exclude):
            if rx.search(title):
                return TitleVerdict(False, f"{EXCLUDED}:{i}")
        return TitleVerdict(True, PASS)
