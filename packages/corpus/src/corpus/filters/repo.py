"""Repository-level eligibility filters (funnel stage B), applied in configuration order.

The first filter a repository fails is recorded as `excluded_by`; the funnel reports how many
repositories remain after each filter.
"""

from datetime import date, timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from corpus.sources.repo_metadata import RepoMetadata


class _Base(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9_]+$")


class Found(_Base):
    type: Literal["found"]


class Public(_Base):
    type: Literal["public"]


class HasDefaultBranch(_Base):
    type: Literal["has_default_branch"]


class NotFork(_Base):
    type: Literal["not_fork"]


class NotMirror(_Base):
    type: Literal["not_mirror"]


class NotArchived(_Base):
    type: Literal["not_archived"]


class NotTemplate(_Base):
    type: Literal["not_template"]


class MinStars(_Base):
    type: Literal["min_stars"]
    min: int = Field(ge=0)


class PushedWithinDays(_Base):
    type: Literal["pushed_within_days"]
    days: int = Field(gt=0)


class LanguageShare(_Base):
    type: Literal["language_share"]
    languages: list[str] = Field(min_length=1)
    min_share: float = Field(gt=0, le=1)


RepoFilter = Annotated[
    Found
    | Public
    | HasDefaultBranch
    | NotFork
    | NotMirror
    | NotArchived
    | NotTemplate
    | MinStars
    | PushedWithinDays
    | LanguageShare,
    Field(discriminator="type"),
]


def passes(f: RepoFilter, m: RepoMetadata, reference: date) -> bool:
    """`reference` is the snapshot date, so activity is judged relative to the snapshot."""
    if isinstance(f, Found):
        return m.found
    if not m.found:
        return False
    match f:
        case Public():
            return m.is_private is False
        case HasDefaultBranch():
            return bool(m.head_sha)
        case NotFork():
            return m.is_fork is False
        case NotMirror():
            return m.is_mirror is False
        case NotArchived():
            return m.is_archived is False
        case NotTemplate():
            return m.is_template is False
        case MinStars(min=n):
            return (m.stars or 0) >= n
        case PushedWithinDays(days=d):
            return m.pushed_at is not None and m.pushed_at.date() >= reference - timedelta(days=d)
        case LanguageShare(languages=langs, min_share=share):
            return language_share(m, langs) >= share
    raise AssertionError(f"unhandled filter {f!r}")


def language_share(m: RepoMetadata, languages: list[str]) -> float:
    sizes = m.languages or {}
    total = sum(sizes.values())
    if total == 0:
        return 0.0
    wanted = {lang.lower() for lang in languages}
    return sum(v for k, v in sizes.items() if k.lower() in wanted) / total


def first_failing(filters: list[RepoFilter], m: RepoMetadata, reference: date) -> str | None:
    for f in filters:
        if not passes(f, m, reference):
            return f.id
    return None
