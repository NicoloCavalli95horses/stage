from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from corpus.config import FiltersConfig, load_config, load_filters
from corpus.filters.repo import first_failing, language_share
from corpus.filters.title import TitleFilter, TitleRule
from corpus.sources.repo_metadata import RepoMetadata

REPO_ROOT = Path(__file__).resolve().parents[3]
REF = date(2026, 12, 22)


def _filters() -> FiltersConfig:
    return load_filters(REPO_ROOT / "configs" / "filters.yaml")[0]


def test_every_discovery_query_has_a_title_rule() -> None:
    queries, _ = load_config(REPO_ROOT / "configs" / "queries.yaml")
    assert {q.id for q in queries.queries} <= set(_filters().title_rules)


@pytest.mark.parametrize(
    ("query_id", "title", "passed"),
    [
        ("pr_plan_gating", "Add plan gating for export", True),
        ("pr_plan_gating", "feat: plan-based gating on API keys", True),
        ("pr_plan_gating", "docs(todo): plan overlays on the gating module", False),
        ("pr_upgrade_required", "Return 402 Upgrade Required on pro routes", True),
        ("pr_upgrade_required", "Upgrade minimal required React Router version", False),
        ("pr_feature_gating", "Feature-gate SSO behind enterprise plan", True),
        ("pr_feature_gating", "Enable feature gates for kubelet", False),
        ("pr_entitlement", "Check entitlements before enabling premium features", True),
        ("pr_entitlement", "Fix macOS entitlements plist for sandbox", False),
        ("pr_free_tier", "Limit exports on the free tier", True),
        ("pr_free_tier", "Deploy on AWS free tier", False),
        ("pr_paywall", "Paywall premium reports", True),
        ("pr_paywall", "Bypass paywall for archive.org links", False),
        ("pr_gate_behind_plan", "Gate AI features by plan", True),
        ("pr_gate_behind_plan", "Gate deployment on test plan", False),
    ],
)
def test_title_rules(query_id: str, title: str, passed: bool) -> None:
    assert TitleFilter(_filters().title_rules).check(query_id, title).passed is passed


def test_title_verdict_names_the_deciding_rule() -> None:
    tf = TitleFilter({"q": TitleRule(include_all=["a", "b"], exclude_any=["x", "y"])})
    assert tf.check("q", "a b").reason == "pass"
    assert tf.check("q", "a").reason == "include_missing:1"
    assert tf.check("q", "a b y").reason == "excluded:1"


def test_invalid_regex_is_rejected() -> None:
    with pytest.raises(ValidationError):
        TitleRule(include_all=["(unclosed"])


def test_first_repo_filter_must_be_found() -> None:
    with pytest.raises(ValidationError, match="found"):
        FiltersConfig.model_validate(
            {"version": 1, "title_rules": {}, "repo_filters": [{"id": "f", "type": "not_fork"}]}
        )


def _meta(**kw) -> RepoMetadata:
    base = dict(
        queried_name="a/b",
        found=True,
        database_id=1,
        name_with_owner="a/b",
        is_fork=False,
        is_template=False,
        is_archived=False,
        is_mirror=False,
        is_private=False,
        stars=500,
        pushed_at=datetime(2026, 11, 1, tzinfo=UTC),
        languages={"TypeScript": 80, "CSS": 20},
        head_sha="0" * 40,
    )
    base.update(kw)
    return RepoMetadata(**base)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("overrides", "excluded_by"),
    [
        ({}, None),
        ({"found": False}, "found"),
        ({"is_private": True}, "public"),
        ({"head_sha": None}, "has_default_branch"),
        ({"is_fork": True}, "not_fork"),
        ({"is_archived": True}, "not_archived"),
        ({"languages": {"Python": 70, "TypeScript": 30}}, "js_ts_scope"),
        ({"stars": 99}, "min_stars"),
        ({"pushed_at": datetime(2025, 12, 1, tzinfo=UTC)}, "active_12m"),
        ({"is_template": True}, None),  # templates are kept on purpose
    ],
)
def test_repo_filters_in_config_order(overrides: dict, excluded_by: str | None) -> None:
    assert first_failing(_filters().repo_filters, _meta(**overrides), REF) == excluded_by


def test_language_share_handles_empty_and_case() -> None:
    assert language_share(_meta(languages={}), ["TypeScript"]) == 0.0
    assert language_share(_meta(languages={"javascript": 1, "Go": 1}), ["JavaScript"]) == 0.5
