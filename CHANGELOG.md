# Changelog

All notable changes to this project are documented here.
Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[Semantic Versioning](https://semver.org/) once the first tool release is cut.

## [Unreleased]

### Added
- 2026-12-22 — `playground/` (`stage-playground`): local FastAPI + plain-JS GUI on
  127.0.0.1 to run GitHub PR-title searches and GraphQL metadata requests by hand, with the
  pipeline's own title rules (editable on the fly) and repository filters, raw responses,
  rate-limit badge, and a read-only explorer of `results/` snapshots. README in Italian.
  UI in English (default), Italian and French; light/dark theme (OS default, persisted);
  `?lang=`, `?theme=` and `#tab` in the URL. Only UI text is translated: query/filter ids,
  regexes and reason codes stay as pipeline data.
- 2026-12-22 — `presentation/` (`stage-present`): from a snapshot, generates booktabs
  tabulars (funnel, per-query, top repositories), `numbers.tex` macros for the text,
  IEEE-column PDF figures (repository funnel, title-rule pass rate, eligible per query,
  star distribution) and PNG previews of everything in `presentation/out/` (tables compiled
  with pdflatex); `--export-paper` copies them into the paper repository.
- 2026-12-22 — Corpus snapshots: `stage-corpus build` turns a discovery run into a snapshot
  in `results/<snapshot_id>/` — PR title filter (stage A), candidate repositories, GitHub
  GraphQL metadata (cached per snapshot, resumable), ordered repository filters (stage B),
  rename deduplication by numeric repo id. Outputs: `manifest.jsonl` (eligible repositories,
  pinned to HEAD SHA), `excluded.csv` (with `excluded_by`), `funnel.csv`, `queries.csv`,
  `title_reasons.csv`, `manifest.schema.json`, `snapshot.json` (run, config hashes, code
  version).
- 2026-12-22 — `configs/filters.yaml`: per-query title rules (`include_all` / `exclude_any`
  regexes, recorded reason per PR) and repository filters (found, public, default branch,
  not fork/mirror/archived, JS/TS byte share >= 0.5, >= 100 stars, pushed in the last 365
  days). Template repositories are kept on purpose.
- 2026-12-22 — `stage-corpus sample-titles`: random samples of PRs passed/rejected by the
  title filter, for manual labelling (precision and loss of the filter).
- 2026-12-22 — GraphQL support in the GitHub client; repository metadata fetched 25 per
  request with adaptive splitting of failing batches.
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
- 2026-12-22 — `stage-corpus discover --resume <run_id>`: finishes an interrupted run with its
  own dates and query list, skipping the queries whose hits were already stored; refuses if
  the query config changed since the run started.

### Changed
- 2026-12-22 — Corpus manifest v0.2.0: `Discovery.pr_count` / `merged_count` (signal strength
  per query) and `Metadata.owner_type` / `generated_from_template`.
- 2026-12-22 — DuckDB store reads timestamps in UTC regardless of the machine's time zone.
- 2026-12-22 — `stage-corpus summary` / `build` default to the latest *completed* run.
- 2026-12-22 — Roadmap §3: folder structure and stack aligned with the actual layout;
  disclosure register and paper moved to separate private repositories.

### Fixed
- 2026-12-22 — CodeQL pack `stage/entitlement-facts`: dependencies installed with
  `codeql pack install` (lock file `codeql-pack.lock.yml` added), `codeql/javascript-all`
  pinned to `^3.0.2` instead of `*`; pack compile-checked.

- 2026-12-22 — PR-title search no longer asks for a page past the 1000-result cap. GitHub can
  return short pages while announcing a larger `total_count`; pagination now stops at page 10
  and the window records `fetched < total_count`. This aborted the first full run with a 422.

### Removed
- 2026-12-22 — `paper/` moved out of this repository (kept private until publication).
