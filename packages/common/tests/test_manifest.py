from datetime import UTC, datetime

from stage_common.manifest import (
    Discovery,
    Eligibility,
    Metadata,
    Platform,
    RepoRecord,
    RepoRef,
)


def test_manifest_record_roundtrip() -> None:
    now = datetime(2026, 12, 19, tzinfo=UTC)
    rec = RepoRecord(
        ref=RepoRef(
            platform=Platform.GITHUB,
            platform_id=1,
            full_name="acme/reportly",
            url="https://github.com/acme/reportly",
            default_branch="main",
            commit_sha="0" * 40,
        ),
        discovered_by=[Discovery(channel="pr_title", query_id="pr_plan_gating")],
        metadata=Metadata(
            stars=120,
            is_fork=False,
            is_template=False,
            is_archived=False,
            license_spdx="MIT",
            pushed_at=now,
            created_at=now,
            languages={"TypeScript": 1000},
        ),
        eligibility=Eligibility(eligible=True),
    )
    assert RepoRecord.model_validate_json(rec.model_dump_json()) == rec
    assert "commit_sha" in RepoRecord.model_json_schema()["$defs"]["RepoRef"]["properties"]
