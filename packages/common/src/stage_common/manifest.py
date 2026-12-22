"""Corpus manifest: the only contract between engine 1 (corpus) and engine 2 (analyzer).

One record per repository. A record pins a commit SHA: a URL alone is not reproducible.
The JSON Schema exported from these models is versioned under results/ with each corpus snapshot.
"""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field

MANIFEST_SCHEMA_VERSION = "0.2.0"


class Platform(StrEnum):
    GITHUB = "github"
    GITLAB = "gitlab"


class RepoRef(BaseModel):
    """Stable identity of a repository at a fixed point in time."""

    platform: Platform
    platform_id: int = Field(description="Numeric repo id; survives renames and transfers.")
    full_name: str = Field(description="owner/name at snapshot time.")
    url: str
    default_branch: str
    commit_sha: str = Field(min_length=40, max_length=40, description="Pinned HEAD analysed.")


class Discovery(BaseModel):
    """Why the repository entered the pool (one entry per channel/query that found it)."""

    channel: str = Field(description="e.g. pr_title, code_pattern, billing_sdk_dependent")
    query_id: str = Field(description="Key of the query in configs/queries.yaml.")
    evidence: str | None = Field(default=None, description="e.g. PR URL or matched dependency.")
    pr_count: int | None = Field(default=None, description="PRs passing the title filter.")
    merged_count: int | None = Field(default=None, description="Of which merged.")


class Metadata(BaseModel):
    stars: int
    is_fork: bool
    is_template: bool
    is_archived: bool
    license_spdx: str | None
    pushed_at: datetime
    created_at: datetime
    languages: dict[str, int] = Field(description="Language -> bytes, as reported by the platform.")
    owner_type: str | None = Field(default=None, description="Organization or User.")
    generated_from_template: str | None = Field(
        default=None, description="owner/name of the template this repo was generated from."
    )


class Measurements(BaseModel):
    loc_total: int | None = None
    loc_server_side: int | None = Field(
        default=None,
        description="Excludes tests, vendor, generated code, fixtures, client-only code.",
    )
    file_count: int | None = None
    frameworks: list[str] = Field(default_factory=list, description="express, next, nestjs, ...")
    billing_signals: list[str] = Field(default_factory=list, description="stripe, paddle, ...")
    has_db_schema: bool | None = None
    is_monorepo: bool | None = None


class Eligibility(BaseModel):
    """Position in the funnel: candidate -> eligible -> analysable."""

    eligible: bool
    analysable: bool | None = None
    excluded_by: str | None = Field(default=None, description="Filter id that excluded the repo.")
    reason: str | None = None


class RepoRecord(BaseModel):
    schema_version: str = MANIFEST_SCHEMA_VERSION
    ref: RepoRef
    discovered_by: list[Discovery]
    metadata: Metadata
    measurements: Measurements = Field(default_factory=Measurements)
    eligibility: Eligibility
