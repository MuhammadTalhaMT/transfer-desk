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


@app.command()
def fetch(
    version: str = typer.Option(None, help="data_version to fetch; default the pinned one; 'latest' pins a fresh upstream copy"),
) -> None:
    """Fetch the pinned data snapshot into data/raw (skips files whose sha256 already matches) and build its DuckDB."""
    from backend.config import settings
    from backend.data.duck import materialise
    from backend.data.fetch import fetch_snapshot

    data_version = fetch_snapshot(settings.raw_dir, version)
    path = materialise(data_version)
    typer.echo(f"data_version {data_version}, duckdb {path.relative_to(settings.root)}")


@app.command()
def backtest(
    start: int = typer.Option(2018, help="first window year (as of 1 July)"),
    end: int = typer.Option(2023, help="last window year (as of 1 July); later windows run past the snapshot's 24-month outcomes"),
    fresh: bool = typer.Option(False, help="ignore window checkpoints in state/backtest/ and recompute"),
) -> None:
    """Run the walk-forward backtest and write reports/backtest.md and reports/backtest.json."""
    from backend.backtest.report import write_report
    from backend.backtest.run import run_backtest
    from backend.config import settings

    report = run_backtest(range(start, end + 1), resume=not fresh, log=typer.echo)
    md, js = write_report(report, settings.reports_dir / "backtest.md")
    typer.echo(f"wrote {md.relative_to(settings.root)} and {js.relative_to(settings.root)} ({report.seconds / 60:.1f} min)")


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="interface to bind"),
    port: int = typer.Option(8000, help="port to listen on"),
    reload: bool = typer.Option(False, help="reload on code changes (development)"),
) -> None:
    """Run the control panel (FastAPI + uvicorn) at http://localhost:8000. Reads ANTHROPIC_API_KEY from the
    environment only; .env files are never loaded."""
    import uvicorn

    uvicorn.run("backend.api.app:app", host=host, port=port, reload=reload, env_file=None)


@app.command()
def mcp() -> None:
    """Run the MCP server on stdio (decision tools only; it cannot approve anything)."""
    from backend.mcp_server.server import main

    main()
