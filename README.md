# STAGE (Static Testing of Access Gating Enforcement)

Static detection of broken access control in **feature gating / entitlement** enforcement:
server-side paths where a principal on a lower tier (free, cancelled subscription,
exhausted quota) can exercise a capability reserved to a higher tier.

Work plan: [doc/ROADMAP_DRAFT.md](doc/ROADMAP_DRAFT.md).

## Layout

```text
configs/        discovery queries, eligibility filters, pinned toolchain (data, versioned)
doc/            roadmap, threat model, ethics, decisions/ (short design notes)
packages/
  common/       shared schemas: corpus manifest (engine 1 -> engine 2 contract), IR
  corpus/       ENGINE 1: discovery, filtering, measurement, funnel  -> `stage-corpus`
  pilot/        Phase 1 LLM pilot cards with verified citations      -> `stage-pilot`
  analyzer/     ENGINE 2: CodeQL fact extraction + entitlement reasoning -> `stage-analyze`
    ql/         CodeQL pack exporting facts (not alerts)
playground/     local web GUI to try the GitHub APIs and our filters by hand -> `stage-playground`
presentation/   LaTeX tables, figures and PNG previews for the paper       -> `stage-present`
fixtures/       minimal vulnerable/fixed apps per bug class
results/        small versioned outputs: manifest snapshots, funnel tables, figure-ready CSV
notebooks/      analysis and figures
docker/         reproducible toolchain image
harness/        local free/pro dynamic confirmation (Phase 8)
data/           (git-ignored) raw API snapshots, clones, CodeQL databases
```

The two engines are independent: the analyzer reads only a corpus manifest snapshot
(`packages/common/src/stage_common/manifest.py`), where every repository is pinned to a
commit SHA.

## Setup

```bash
uv sync            # creates .venv with all workspace packages
uv run pytest      # tests
uv run stage-corpus --help
```

## Building the corpus (engine 1)

Requires a GitHub token: `GITHUB_TOKEN`, or a logged-in GitHub CLI (`gh auth login`).

```bash
uv run stage-corpus discover                       # all queries in configs/queries.yaml
uv run stage-corpus discover --only pr_paywall --since 2024-01-01
uv run stage-corpus discover --resume <run_id>     # finish an interrupted run (same dates, queries)
uv run stage-corpus summary                        # latest run: PRs and unique repos per query
uv run stage-corpus build                          # latest run -> results/corpus-<date>/
uv run stage-corpus sample-titles --snapshot-id corpus-<date>   # samples to label by hand
```

Runs are stored in `data/corpus.duckdb`; raw API responses in `data/runs/`. A snapshot
(`results/<snapshot_id>/`) contains the manifest of eligible repositories, the excluded ones
with the filter that excluded them, and the funnel. Discovery queries and filters are data,
in `configs/queries.yaml` and `configs/filters.yaml`; their hashes are stored with each
snapshot.

## Ethics

Only published open-source code is analysed. Dynamic confirmation runs only on local
instances. Vulnerability details are never committed here: findings are disclosed
privately to maintainers and tracked in a separate private repository.
