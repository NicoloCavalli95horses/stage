"""Command-line entry point. Engine 1: discover, filter and measure candidate repositories."""

import csv
import subprocess
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated

import typer

from corpus.config import load_config, load_filters
from corpus.github.client import GitHubClient, RawRecorder, resolve_token
from corpus.snapshot import SnapshotParams, build_snapshot
from corpus.sources.pr_titles import search_pr_titles
from corpus.sources.repo_metadata import fetch_repo_metadata
from corpus.store import Store

HELP = "Engine 1: discover, filter and measure candidate repositories."
app = typer.Typer(help=HELP, no_args_is_help=True)

DEFAULT_CONFIG = Path("configs/queries.yaml")
DEFAULT_DB = Path("data/corpus.duckdb")
DEFAULT_RUNS = Path("data/runs")
DEFAULT_FILTERS = Path("configs/filters.yaml")
DEFAULT_RESULTS = Path("results")


@app.callback()
def main() -> None:
    """Keep subcommand mode as commands are added."""


@app.command()
def version() -> None:
    """Print the package version."""
    from importlib.metadata import version as v

    typer.echo(v("stage-corpus"))


@app.command()
def discover(
    config: Annotated[Path, typer.Option(help="Discovery queries.")] = DEFAULT_CONFIG,
    db: Annotated[Path, typer.Option(help="DuckDB file.")] = DEFAULT_DB,
    runs_dir: Annotated[Path, typer.Option(help="Raw API snapshots.")] = DEFAULT_RUNS,
    only: Annotated[list[str] | None, typer.Option(help="Run only these query ids.")] = None,
    since: Annotated[str | None, typer.Option(help="Override defaults.since (YYYY-MM-DD).")] = None,
    until: Annotated[str | None, typer.Option(help="Override defaults.until (YYYY-MM-DD).")] = None,
    resume: Annotated[
        str | None, typer.Option(help="Finish an interrupted run with its own dates and queries.")
    ] = None,
) -> None:
    """Run the pr_title discovery channel and store every hit with its provenance."""
    cfg, cfg_sha = load_config(config)
    store = Store(db)
    if resume:
        run_id = resume
        start, end, wanted, done = _resume_plan(store, run_id, cfg_sha, only, since, until)
        queries = [q for q in cfg.queries if q.id in wanted and q.id not in done]
        typer.echo(f"resuming {run_id}: {len(done)} queries done, {len(queries)} to run")
        for q in queries:
            store.drop_query(run_id, q.id)
    else:
        queries = [q for q in cfg.queries if not only or q.id in only]
        if only and len(queries) != len(set(only)):
            known = {q.id for q in cfg.queries}
            raise typer.BadParameter(f"unknown query ids: {sorted(set(only) - known)}")
        start = date.fromisoformat(since) if since else cfg.defaults.since
        end = (
            date.fromisoformat(until) if until else (cfg.defaults.until or datetime.now(UTC).date())
        )
        run_id = "pr_title-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        params = {
            "since": start.isoformat(),
            "until": end.isoformat(),
            "queries": [q.id for q in queries],
        }
        store.start_run(run_id, "pr_title", cfg_sha, _code_version(), params)
    client = GitHubClient(resolve_token(), recorder=RawRecorder(runs_dir / run_id / "raw.jsonl.gz"))
    try:
        for q in queries:
            hits = list(
                search_pr_titles(
                    client, q.terms, start, end,
                    on_window=lambda w, qid=q.id: store.add_window(run_id, qid, w),
                )
            )  # fmt: skip
            store.add_hits(run_id, q.id, hits)
            typer.echo(f"{q.id:<28} {len(hits):>6} PRs")
        store.finish_run(run_id)
    finally:
        client.close()
    _print_summary(store, run_id)
    store.close()


def _resume_plan(
    store: Store,
    run_id: str,
    cfg_sha: str,
    only: list[str] | None,
    since: str | None,
    until: str | None,
) -> tuple[date, date, list[str], set[str]]:
    if only or since or until:
        raise typer.BadParameter("--resume reuses the run's own queries and dates")
    info = store.run_info(run_id)
    if info is None:
        raise typer.BadParameter(f"unknown run: {run_id}")
    sha, params, finished = info
    if finished:
        raise typer.BadParameter(f"run {run_id} already finished")
    if sha != cfg_sha:
        raise typer.BadParameter("the query config changed since the run started")
    start, end = date.fromisoformat(params["since"]), date.fromisoformat(params["until"])
    return start, end, list(params["queries"]), store.completed_queries(run_id)


@app.command()
def summary(
    db: Annotated[Path, typer.Option(help="DuckDB file.")] = DEFAULT_DB,
    run: Annotated[str | None, typer.Option(help="Run id (default: latest).")] = None,
) -> None:
    """Per-query PR hits and unique repositories for a discovery run."""
    store = Store(db)
    run_id = run or store.latest_run()
    if run_id is None:
        typer.echo("no runs in the database", err=True)
        raise typer.Exit(1)
    _print_summary(store, run_id)
    store.close()


@app.command()
def build(
    run: Annotated[str | None, typer.Option(help="Discovery run (default: latest).")] = None,
    snapshot_id: Annotated[
        str | None, typer.Option(help="Default: corpus-<reference date>.")
    ] = None,
    reference_date: Annotated[
        str | None, typer.Option(help="Date for activity filters (default: today).")
    ] = None,
    filters: Annotated[Path, typer.Option(help="Funnel filters.")] = DEFAULT_FILTERS,
    db: Annotated[Path, typer.Option(help="DuckDB file.")] = DEFAULT_DB,
    results_dir: Annotated[Path, typer.Option(help="Snapshot outputs.")] = DEFAULT_RESULTS,
    runs_dir: Annotated[Path, typer.Option(help="Raw API snapshots.")] = DEFAULT_RUNS,
) -> None:
    """Filter a discovery run, fetch repository metadata and write a corpus snapshot."""
    fcfg, fsha = load_filters(filters)
    ref = date.fromisoformat(reference_date) if reference_date else datetime.now(UTC).date()
    sid = snapshot_id or f"corpus-{ref.isoformat()}"
    store = Store(db)
    run_id = run or store.latest_run()
    if run_id is None:
        typer.echo("no completed discovery run in the database", err=True)
        raise typer.Exit(1)
    client = GitHubClient(
        resolve_token(), recorder=RawRecorder(runs_dir / sid / "graphql.jsonl.gz")
    )
    try:
        funnel = build_snapshot(
            store,
            lambda names: fetch_repo_metadata(client, names),
            SnapshotParams(sid, run_id, ref, fcfg, fsha, _code_version()),
            results_dir,
            log=typer.echo,
        )
    finally:
        client.close()
        store.close()
    typer.echo(f"\nsnapshot {sid} (run {run_id}) -> {results_dir / sid}")
    for s in funnel:
        typer.echo(f"{s.order:>2} {s.step_id:<22} {s.unit:<4} {s.remaining:>7}")


@app.command("sample-titles")
def sample_titles(
    snapshot_id: Annotated[str, typer.Option(help="Snapshot to sample from.")],
    n: Annotated[int, typer.Option(help="PRs per stratum (passed / rejected).")] = 100,
    seed: Annotated[int, typer.Option(help="Sampling seed.")] = 1,
    db: Annotated[Path, typer.Option(help="DuckDB file.")] = DEFAULT_DB,
    results_dir: Annotated[Path, typer.Option(help="Snapshot outputs.")] = DEFAULT_RESULTS,
) -> None:
    """Write random PR samples (passed and rejected by the title filter) for manual labelling.

    Fill the `relevant` column (y/n): passed samples estimate precision, rejected samples
    estimate what the filter loses.
    """
    store = Store(db)
    out = results_dir / snapshot_id / "labels"
    out.mkdir(parents=True, exist_ok=True)
    for stratum, passed in (("passed", True), ("rejected", False)):
        rows = store.con.execute(
            """
            SELECT e.query_id, e.reason, h.repo_full_name, h.title, h.html_url, '' AS relevant
            FROM pr_title_eval e
            JOIN snapshots s USING (snapshot_id)
            JOIN pr_hits h ON h.run_id = s.run_id AND h.query_id = e.query_id
                          AND h.item_id = e.item_id
            WHERE e.snapshot_id = ? AND e.passed = ?
            ORDER BY hash(e.item_id + ?) LIMIT ?
            """,
            [snapshot_id, passed, seed, n],
        ).fetchall()
        path = out / f"title_sample_{stratum}_seed{seed}.csv"
        with path.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["query_id", "reason", "repo", "title", "url", "relevant"])
            w.writerows(rows)
        typer.echo(f"{len(rows):>4} -> {path}")
    store.close()


def _print_summary(store: Store, run_id: str) -> None:
    typer.echo(f"\nrun {run_id}")
    typer.echo(f"{'query':<28} {'PRs':>6} {'repos':>6}")
    for query_id, prs, repos in store.summary(run_id):
        typer.echo(f"{query_id:<28} {prs:>6} {repos:>6}")
    truncated = store.truncated_windows(run_id)
    if truncated:
        typer.echo(f"WARNING: {truncated} single-day windows exceeded the 1000-result cap")


def _code_version() -> str:
    out = subprocess.run(
        ["git", "describe", "--always", "--dirty"], capture_output=True, text=True, check=False
    )
    return out.stdout.strip() or "unknown"
