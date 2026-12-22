"""Command-line entry point. Engine 1: discover, filter and measure candidate repositories."""

import typer

HELP = "Engine 1: discover, filter and measure candidate repositories."
app = typer.Typer(help=HELP, no_args_is_help=True)


@app.callback()
def main() -> None:
    """Keep subcommand mode as commands are added."""


@app.command()
def version() -> None:
    """Print the package version."""
    from importlib.metadata import version as v

    typer.echo(v("stage-corpus"))
