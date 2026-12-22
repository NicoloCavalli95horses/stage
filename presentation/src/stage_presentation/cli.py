"""stage-present: paper assets from corpus snapshots."""

from pathlib import Path
from typing import Annotated

import typer

from stage_presentation.data import list_snapshots, load_snapshot
from stage_presentation.render import build_assets, export_to_paper

app = typer.Typer(help="Generate LaTeX tables, figures and PNG previews from corpus snapshots.",
                  no_args_is_help=True)  # fmt: skip

DEFAULT_RESULTS = Path("results")
DEFAULT_OUT = Path("presentation/out")


@app.command("list")
def list_cmd(
    results: Annotated[Path, typer.Option(help="Snapshot directory.")] = DEFAULT_RESULTS,
) -> None:
    """List the snapshots available in results/."""
    for sid in list_snapshots(results):
        typer.echo(sid)


@app.command()
def build(
    snapshot_id: Annotated[str | None, typer.Option(help="Default: most recent.")] = None,
    results: Annotated[Path, typer.Option(help="Snapshot directory.")] = DEFAULT_RESULTS,
    out: Annotated[Path, typer.Option(help="Output directory.")] = DEFAULT_OUT,
    png_tables: Annotated[bool, typer.Option(help="Compile tables to PNG (pdflatex).")] = True,
    export_paper: Annotated[
        Path | None, typer.Option(help="Paper repo: copy .tex to tables/, PDFs to charts/.")
    ] = None,
) -> None:
    """Write tex/, figures/ and png/ under <out>/<snapshot_id>/."""
    available = list_snapshots(results)
    if not available:
        typer.echo(f"no snapshots in {results}: run `stage-corpus build` first", err=True)
        raise typer.Exit(1)
    sid = snapshot_id or available[-1]
    s = load_snapshot(results, sid)
    for path in build_assets(s, out, png_tables=png_tables):
        typer.echo(path)
    if export_paper is not None:
        for path in export_to_paper(s, out, export_paper):
            typer.echo(f"exported -> {path}")
