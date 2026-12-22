"""Discovery configuration (configs/queries.yaml). Queries are data: their ids end up in the
manifest (`Discovery.query_id`) and in every stored hit."""

import hashlib
from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

from corpus.filters.repo import RepoFilter
from corpus.filters.title import TitleRule


class QuerySpec(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9_]+$")
    channel: Literal["pr_title"]
    terms: str = Field(description="Search terms; the channel adds its own qualifiers.")
    notes: str | None = None


class Defaults(BaseModel):
    since: date
    until: date | None = Field(default=None, description="None means the day of the run.")


class DiscoveryConfig(BaseModel):
    version: int
    defaults: Defaults
    queries: list[QuerySpec]

    @model_validator(mode="after")
    def _unique_ids(self) -> "DiscoveryConfig":
        ids = [q.id for q in self.queries]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            raise ValueError(f"duplicate query ids: {sorted(dupes)}")
        return self


def load_config(path: Path) -> tuple[DiscoveryConfig, str]:
    """Return the parsed config and the sha256 of its bytes (stored with each run)."""
    raw = path.read_bytes()
    return DiscoveryConfig.model_validate(yaml.safe_load(raw)), hashlib.sha256(raw).hexdigest()


class FiltersConfig(BaseModel):
    version: int
    title_rules: dict[str, TitleRule]
    repo_filters: list[RepoFilter]

    @model_validator(mode="after")
    def _unique_filter_ids(self) -> "FiltersConfig":
        if not self.repo_filters or self.repo_filters[0].type != "found":
            raise ValueError("the first repo filter must be of type 'found'")
        ids = [f.id for f in self.repo_filters]
        if len(ids) != len(set(ids)):
            raise ValueError(f"duplicate repo filter ids: {ids}")
        return self


def load_filters(path: Path) -> tuple[FiltersConfig, str]:
    raw = path.read_bytes()
    return FiltersConfig.model_validate(yaml.safe_load(raw)), hashlib.sha256(raw).hexdigest()
