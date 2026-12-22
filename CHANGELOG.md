# Changelog

All notable changes to this project are documented here.
Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[Semantic Versioning](https://semver.org/) once the first tool release is cut.

## [Unreleased]

### Added
- 2026-12-22 — Engine 1, discovery channel `pr_title`: `stage-corpus discover` searches PR
  titles on GitHub, splits date windows over the 1000-result search cap, handles primary and
  secondary rate limits, records every raw API response (`data/runs/<run_id>/raw.jsonl.gz`)
  and stores runs, search windows and PR hits in DuckDB (`data/corpus.duckdb`).
  `stage-corpus summary` prints per-query PRs and unique repositories.
- 2026-12-22 — `configs/queries.yaml`: 16 initial PR-title queries (feature/plan gating,
  paywall, plan limits, upgrade required, premium/pro feature, entitlement, quotas, seats,
  free plan/tier), with config sha256 stored per run.
- 2026-12-22 — Tests for the GitHub client (rate limits, retries, recording), window
  splitting and pagination (in-memory fake of `/search/issues`), store and config.
- 2026-12-22 — Project skeleton: `uv` workspace (Python 3.12) with four packages:
  `common` (corpus manifest schema, the engine 1 → engine 2 contract),
  `corpus` (engine 1, CLI `stage-corpus`), `pilot` (Phase 1 LLM pilot, CLI `stage-pilot`),
  `analyzer` (engine 2, CLI `stage-analyze`, with CodeQL fact-export pack in `ql/`).
- 2026-12-22 — Corpus manifest v0.1.0 (`stage_common.manifest`): one record per repository,
  pinned to a commit SHA, with discovery provenance, metadata, measurements and funnel position.
- 2026-12-22 — Versioned configs: `configs/queries.yaml`, `configs/filters.yaml`,
  `configs/toolchain.yaml` (CodeQL 2.26.3).
- 2026-12-22 — `docker/Dockerfile` draft for a reproducible toolchain (not built yet).
- 2026-12-22 — Smoke tests (manifest round-trip, CLI help); ruff and pyright configuration.
- 2026-12-22 — `README.md` with layout, setup and ethics notes; this changelog.

### Changed
- 2026-12-22 — Roadmap §3: folder structure and stack aligned with the actual layout;
  disclosure register and paper moved to separate private repositories.

### Fixed
- 2026-12-22 — CodeQL pack `stage/entitlement-facts`: dependencies installed with
  `codeql pack install` (lock file `codeql-pack.lock.yml` added), `codeql/javascript-all`
  pinned to `^3.0.2` instead of `*`; pack compile-checked.

### Removed
- 2026-12-22 — `paper/` moved out of this repository (kept private until publication).
