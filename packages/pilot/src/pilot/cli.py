"""Command-line entry point. Phase 1 LLM pilot: structured repo cards with verified citations."""

import typer

HELP = "Phase 1 LLM pilot: structured repo cards with verified citations."
app = typer.Typer(help=HELP, no_args_is_help=True)


@app.callback()
def main() -> None:
    """Keep subcommand mode as commands are added."""


@app.command()
def version() -> None:
    """Print the package version."""
    from importlib.metadata import version as v

    typer.echo(v("stage-pilot"))
