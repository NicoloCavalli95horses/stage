"""Command-line entry point. Engine 2: static detection of entitlement BAC."""

import typer

HELP = "Engine 2: static detection of entitlement BAC."
app = typer.Typer(help=HELP, no_args_is_help=True)


@app.callback()
def main() -> None:
    """Keep subcommand mode as commands are added."""


@app.command()
def version() -> None:
    """Print the package version."""
    from importlib.metadata import version as v

    typer.echo(v("stage-analyzer"))
