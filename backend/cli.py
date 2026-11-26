"""`tda` command line. Subcommands are registered by their owning modules."""

import typer

app = typer.Typer(help="Transfer decision agent", no_args_is_help=True)


@app.command()
def version() -> None:
    """Print the package version."""
    typer.echo("transfer-decision-agent 0.1.0")


@app.command("eval")
def eval_cmd(
    offline: bool = typer.Option(
        False, "--offline", help="score the offline reader on all three case sets instead (no API calls, no cost); "
        "writes reports/eval_offline.md (refused when it exists: that file holds the scored-once result)"
    ),
    rescore: bool = typer.Option(
        False, "--rescore", help="with --offline: append one 'after review fixes' section to reports/eval_offline.md, "
        "keeping the scored-once result above it"
    ),
) -> None:
    """Run the NL-to-Spec eval with the live model and write reports/eval.md (billed; needs ANTHROPIC_API_KEY)."""
    import importlib.util

    import anthropic

    from backend.agent.llm import MissingAPIKey
    from backend.config import settings

    # evals/ is not part of the installed package, so load the runner from the repo by path.
    spec = importlib.util.spec_from_file_location("run_eval", settings.root / "evals" / "run_eval.py")
    run_eval = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(run_eval)
    if offline:
        try:
            run_eval.run_offline(rescore=rescore)
        except (FileExistsError, FileNotFoundError) as exc:
            typer.echo(f"tda eval: {exc}", err=True)
            raise typer.Exit(code=2) from None
        return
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
    refresh_wikidata: bool = typer.Option(
        False, help="also run the live Wikidata export into a new file and print its sha256 (the pin is not changed)"
    ),
    refresh_photos: bool = typer.Option(
        False, help="also export Wikidata player photos (P18) with their Commons credits into a new file beside "
        "data/raw-ext (the shipped data/pinned/wikidata_photos.csv.gz is not changed)",
    ),
) -> None:
    """Fetch the pinned data snapshot into data/raw and the pinned external files (EA FC, injuries, Wikidata,
    football-data.co.uk) into data/raw-ext, skipping files whose sha256 already matches, and build the DuckDB.
    Wikidata comes from the repo (data/pinned/); no Wikidata query runs unless --refresh-wikidata is given.

    Exit 1 when any core file (snapshot, EA, injuries, Wikidata) fails. Failed football-data.co.uk files are
    reported and the DuckDB is built without the `odds` table (exit 0): odds never block the core snapshot."""
    from backend.config import settings
    from backend.data.duck import materialise, meta_of
    from backend.data.fetch import ExternalFetchFailed, fetch_external, fetch_snapshot
    from backend.data.fetch import refresh_wikidata as run_refresh

    data_version = fetch_snapshot(settings.raw_dir, version)
    odds_failed: list[str] = []
    try:
        fetch_external(log=typer.echo)
    except ExternalFetchFailed as exc:
        typer.echo(f"tda fetch: {exc}", err=True)
        if not exc.odds_only:
            raise typer.Exit(code=1) from None
        odds_failed = sorted(exc.failed)
    path = materialise(data_version)
    typer.echo(f"data_version {data_version}, duckdb {path.relative_to(settings.root)}")
    # what the database holds, read from its meta: it may be an earlier build, reused because it is current
    odds_status = meta_of(path).get("odds_status", "unknown")
    if odds_status != "complete":
        typer.echo(f"tda fetch: the DuckDB has no odds table (odds_status: {odds_status})", err=True)
    elif odds_failed:
        typer.echo(
            f"tda fetch: {len(odds_failed)} football-data.co.uk file(s) failed ({', '.join(odds_failed)}); "
            "the DuckDB is an earlier build whose odds matched their pins (odds_status: complete)",
            err=True,
        )
    if refresh_wikidata:
        try:
            run_refresh(log=typer.echo)
        except Exception as exc:  # noqa: BLE001 - the query service fails in many ways; report it, no traceback
            typer.echo(f"tda fetch: Wikidata refresh failed: {exc}", err=True)
            raise typer.Exit(code=1) from None
    if refresh_photos:
        from backend.data.photos.export import refresh_photos as run_photos

        try:
            run_photos(log=typer.echo)
        except Exception as exc:  # noqa: BLE001 - network and API failures are reported, no traceback
            typer.echo(f"tda fetch: photo refresh failed: {exc}", err=True)
            raise typer.Exit(code=1) from None


@app.command()
def backtest(
    start: int = typer.Option(2018, help="first window year (as of 1 July)"),
    end: int = typer.Option(2023, help="last window year (as of 1 July); later windows run past the snapshot's 24-month outcomes"),
    fresh: bool = typer.Option(False, help="ignore window checkpoints in state/backtest/ and recompute"),
    skip_fee_paid: bool = typer.Option(False, "--skip-fee-paid", help="skip the second run on the fee-paid sign_one questions (the report's secondary table)"),
) -> None:
    """Run the walk-forward backtest and write reports/backtest.md, reports/backtest.json (summaries) and
    reports/backtest_cases.parquet (one row per question and club-window)."""
    import time

    from backend.backtest.report import write_report
    from backend.backtest.run import run_backtest
    from backend.config import settings

    def took(s: float) -> str:
        return f"{s:.0f}s" if s < 60 else f"{s / 60:.1f} min"

    t0 = time.perf_counter()
    report = run_backtest(range(start, end + 1), resume=not fresh, log=typer.echo)
    # the old fee-paid question set, for the report's secondary table (its own checkpoints)
    if not skip_fee_paid:
        report.fee_paid = run_backtest(range(start, end + 1), resume=not fresh, log=typer.echo, source="fee_paid").windows
    paths = write_report(report, settings.reports_dir / "backtest.md")
    # On a resumed run most windows load from checkpoints, so this run's time alone would read as "0.0 min";
    # the windows' own compute time (stored in each checkpoint) is shown beside it.
    windows = sum(w.seconds for w in report.windows + report.fee_paid)
    names = ", ".join(str(p.relative_to(settings.root)) for p in paths)
    typer.echo(f"wrote {names} (this run {took(time.perf_counter() - t0)}; window compute {took(windows)} over {len(report.windows) + len(report.fee_paid)} windows)")


@app.command()
def sweep(
    part: str = typer.Option(None, help="weights | minutes | horizon | floor: run one part and write its partial result"),
    value: int = typer.Option(None, help="one grid value of the minutes or horizon part (450/900/1350/1800 or 12/24/36)"),
    assemble: bool = typer.Option(False, "--assemble", help="merge the partial results into reports/sweep.json and reports/sweep.md"),
    estimate: bool = typer.Option(False, "--estimate", help="print the expected runtime of each part and exit"),
) -> None:
    """Tune the fixed numbers on the 2018 and 2019 windows and report them on 2020 to 2023 (reports/sweep.json).

    Run `tda backtest` first (the weight grid and every default row come from its window checkpoints), then
    the parts, which may run as parallel processes, then `tda sweep --assemble`. With no option, runs every
    part in this process and assembles."""
    from backend.backtest import sweep as sw

    typer.echo(sw.estimate_text())
    if estimate:
        return
    try:
        if part is not None:
            sw.run_part(part, value, log=typer.echo)
        elif value is not None:
            raise ValueError("--value needs --part")
        if assemble or (part is None and value is None):
            if part is None and not assemble:
                for p in sw.PARTS:
                    sw.run_part(p, log=typer.echo)
            sw.assemble(log=typer.echo)
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        typer.echo(f"tda sweep: {exc}", err=True)
        raise typer.Exit(code=2) from None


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
