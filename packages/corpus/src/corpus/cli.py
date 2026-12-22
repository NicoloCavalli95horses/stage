"""Command-line entry point. Engine 1: discover, filter and measure candidate repositories."""

import subprocess
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated

import typer

from corpus.config import load_config
from corpus.github.client import GitHubClient, RawRecorder, resolve_token
from corpus.sources.pr_titles import search_pr_titles
from corpus.store import Store

HELP = "Engine 1: discover, filter and measure candidate repositories."
app = typer.Typer(help=HELP, no_args_is_help=True)

DEFAULT_CONFIG = Path("configs/queries.yaml")
DEFAULT_DB = Path("data/corpus.duckdb")
DEFAULT_RUNS = Path("data/runs")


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
) -> None:
    """Run the pr_title discovery channel and store every hit with its provenance."""
    cfg, cfg_sha = load_config(config)
    queries = [q for q in cfg.queries if not only or q.id in only]
    if only and len(queries) != len(set(only)):
        known = {q.id for q in cfg.queries}
        raise typer.BadParameter(f"unknown query ids: {sorted(set(only) - known)}")
    start = date.fromisoformat(since) if since else cfg.defaults.since
    end = date.fromisoformat(until) if until else (cfg.defaults.until or datetime.now(UTC).date())

    run_id = "pr_title-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    store = Store(db)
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
