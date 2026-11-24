"""`tda` command line. Subcommands are registered by their owning modules."""

import typer

app = typer.Typer(help="Transfer decision agent", no_args_is_help=True)


@app.command()
def version() -> None:
    """Print the package version."""
    typer.echo("transfer-decision-agent 0.1.0")


@app.command("eval")
def eval_cmd() -> None:
    """Run the NL-to-Spec eval with the live model and write reports/eval.md (billed; needs ANTHROPIC_API_KEY)."""
    import importlib.util

    import anthropic

    from backend.agent.llm import MissingAPIKey
    from backend.config import settings

    # evals/ is not part of the installed package, so load the runner from the repo by path.
    spec = importlib.util.spec_from_file_location("run_eval", settings.root / "evals" / "run_eval.py")
    run_eval = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(run_eval)
    try:
        run_eval.run()
    except MissingAPIKey as exc:
        typer.echo(f"tda eval: {exc}", err=True)
        raise typer.Exit(code=2) from None
    except anthropic.AuthenticationError:
        typer.echo("tda eval: the API rejected ANTHROPIC_API_KEY (authentication error). Check the key.", err=True)
        raise typer.Exit(code=2) from None
