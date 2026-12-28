from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer
from dotenv import load_dotenv
from rich.console import Console
from rich.table import Table

_repo_env = Path(__file__).resolve().parents[2] / ".env"
load_dotenv(dotenv_path=_repo_env if _repo_env.exists() else None, override=False)

from .evals import load_suite_yaml, render_eval_markdown, run_eval_suite_trials
from .models import ChaosRule
from .redteam import generate_redteam_rules
from .replay import diff_traces, fork_trace_snapshot
from .store import DEFAULT_DB_PATH, TraceStore

app = typer.Typer(
    name="agentreplay",
    help="Deterministic flight recorder, chaos tester, and 3-tier regression eval platform for AI agents.",
    no_args_is_help=True,
)
console = Console()


@app.command()
def list(
    db: str = typer.Option(DEFAULT_DB_PATH, "--db", help="Path to SQLite trace DB."),
    limit: int = typer.Option(25, "--limit", help="Max traces to show."),
) -> None:
    """List recorded traces."""
    store = TraceStore(db)
    traces = store.list_traces(limit=limit)
    table = Table(title="AgentReplay Traces")
    table.add_column("ID", style="cyan")
    table.add_column("Agent")
    table.add_column("Version")
    table.add_column("Status")
    table.add_column("Spans", justify="right")
    table.add_column("Tokens", justify="right")
    table.add_column("Latency", justify="right")
    table.add_column("Tags")
    for tr in traces:
        color = "green" if tr.status == "ok" else "red" if tr.status == "error" else "yellow"
        table.add_row(
            tr.id,
            tr.agent_name,
            tr.version_tag,
            f"[{color}]{tr.status}[/{color}]",
            str(tr.span_count),
            str(tr.total_tokens_in + tr.total_tokens_out),
            f"{tr.total_latency_ms:.1f}ms",
            ", ".join(tr.tags),
        )
    console.print(table)


@app.command()
def diff(
    baseline_id: str,
    candidate_id: str,
    db: str = typer.Option(DEFAULT_DB_PATH, "--db"),
) -> None:
    """Compare two execution DAGs and print edit distance + span deltas."""
    store = TraceStore(db)
    d = diff_traces(store, baseline_id, candidate_id)
    console.print(f"[bold]DAG Edit Distance:[/bold] {d.dag_edit_distance}  |  [bold]Similarity:[/bold] {d.similarity_score:.1%}")
    console.print(f"[bold]Tokens Δ:[/bold] {d.token_delta:+d}  |  [bold]Latency Δ:[/bold] {d.latency_delta_ms:+.1f}ms  |  [bold]Replayed:[/bold] {d.replayed_span_count}")
    table = Table(title="Span Trajectory Diff")
    table.add_column("Change")
    table.add_column("Type")
    table.add_column("Span")
    table.add_column("Notes")
    for item in d.items:
        table.add_row(item.change, item.span_type, item.name, "; ".join(item.notes))
    console.print(table)


@app.command()
def fork(
    source_trace_id: str,
    from_span: Optional[str] = typer.Option(None, "--from-span", help="Span ID to fork from."),
    chaos_target: Optional[str] = typer.Option(None, "--chaos-target", help="Span name to inject chaos into."),
    fault: Optional[str] = typer.Option(None, "--fault", help="Chaos fault name (http_500, timeout, etc.)."),
    db: str = typer.Option(DEFAULT_DB_PATH, "--db"),
) -> None:
    """Create a forked snapshot trace with optional chaos fault injection."""
    store = TraceStore(db)
    rules = []
    if chaos_target and fault:
        rules.append(ChaosRule(target_name=chaos_target, fault=fault))  # type: ignore[arg-type]
    detail = fork_trace_snapshot(
        store,
        source_trace_id,
        fork_from_span_id=from_span,
        chaos_rules=rules,
        version_tag="cli-fork",
    )
    console.print(f"Created fork [cyan]{detail.trace.id}[/cyan] (status={detail.trace.status}, spans={detail.trace.span_count})")


@app.command()
def eval(
    suite_path: str = typer.Argument(..., help="Path to eval_suite.yaml"),
    db: str = typer.Option(DEFAULT_DB_PATH, "--db"),
    fail_below: Optional[float] = typer.Option(None, "--fail-below", help="Minimum passing overall score."),
    trials: int = typer.Option(1, "--trials", min=1, help="Number of repeated trials to compute mean ± std, pass@1, pass@k, and p50/p95 latency."),
    use_judge: bool = typer.Option(False, "--judge", help="Enable LLM-as-a-Judge tier (uses Gemini if key set)."),
    report: Optional[str] = typer.Option(None, "--report", help="Write Markdown PR summary to this path."),
) -> None:
    """Run a 3-tier regression eval suite and optionally fail CI below threshold."""
    store = TraceStore(db)
    suite = load_suite_yaml(suite_path)
    run, summary = run_eval_suite_trials(
        store,
        suite,
        trials=trials,
        fail_below=fail_below,
        use_judge=True if use_judge else None,
    )
    md = render_eval_markdown(run, trial_summary=summary if trials > 1 else None)
    console.print(md)
    if trials > 1:
        ov = summary["overall"]
        table = Table(title=f"Multi-Trial Summary (n={ov['n']})")
        table.add_column("Case")
        table.add_column("Mean ± Std", justify="right")
        table.add_column("pass@1", justify="right")
        table.add_column(f"pass@{ov['k']}", justify="right")
        for cs in summary["cases"]:
            table.add_row(
                cs["case_name"],
                f"{cs['mean']:.1%} ± {cs['std']:.1%}",
                f"{cs['pass_at_1']:.1%}",
                f"{cs['pass_at_k']:.1%}",
            )
        console.print(table)
        console.print(
            f"[bold]Overall:[/bold] mean={ov['mean']:.1%} ± {ov['std']:.1%} · "
            f"pass@1={ov['pass_at_1']:.1%} · pass@{ov['k']}={ov['pass_at_k']:.1%} · "
            f"p50={ov['p50_ms']:.1f}ms · p95={ov['p95_ms']:.1f}ms"
        )
    if report:
        Path(report).write_text(md, encoding="utf-8")
        console.print(f"Wrote report to [green]{report}[/green]")
    if not run.passed_gate:
        raise typer.Exit(code=1)


@app.command("export-cassette")
def export_cassette(
    trace_id: str,
    out: str = typer.Option(..., "--out", help="Output JSON path."),
    db: str = typer.Option(DEFAULT_DB_PATH, "--db"),
) -> None:
    """Export a recorded trace as a reusable JSON replay cassette."""
    store = TraceStore(db)
    cassette = store.export_cassette(trace_id)
    Path(out).write_text(json.dumps(cassette.model_dump(), indent=2), encoding="utf-8")
    console.print(f"Exported cassette [cyan]{cassette.id}[/cyan] -> {out}")


@app.command("import-cassette")
def import_cassette(
    cassette_path: str = typer.Argument(..., help="Path to JSON cassette file."),
    db: str = typer.Option(DEFAULT_DB_PATH, "--db"),
    tag: str = typer.Option("cassette", "--tag"),
) -> None:
    """Import a committed JSON cassette file into SQLite as a replayable trace."""
    store = TraceStore(db)
    detail = store.import_cassette(cassette_path, version_tag=tag)
    console.print(
        f"Imported cassette [cyan]{cassette_path}[/cyan] -> trace [green]{detail.trace.id}[/green] "
        f"({detail.trace.span_count} spans)"
    )


@app.command()
def redteam(
    trace_id: str,
    gemini: bool = typer.Option(False, "--gemini", help="Augment rules with Gemini 3.8 Flash."),
    db: str = typer.Option(DEFAULT_DB_PATH, "--db"),
) -> None:
    """Generate adversarial chaos rules targeting a trace's tools and retrieval steps."""
    store = TraceStore(db)
    detail = store.get_trace_detail(trace_id)
    if not detail:
        console.print(f"[red]Trace not found: {trace_id}[/red]")
        raise typer.Exit(code=1)
    rules = generate_redteam_rules(detail, use_gemini=gemini)
    console.print(json.dumps(rules, indent=2))


@app.command("mcp-proxy")
def mcp_proxy(
    command: str = typer.Option(..., "--command", help="Command launching the upstream stdio MCP server."),
    server_name: str = typer.Option("mcp_server", "--name", help="Label for the trace."),
    replay_trace_id: Optional[str] = typer.Option(None, "--replay", help="Replay MCP outputs from a recorded trace ID."),
    replay_mode: str = typer.Option("strict_hash", "--mode", help="Replay mode: strict_hash (default), step_index, or hybrid."),
    allow_live_fallback: bool = typer.Option(False, "--allow-live-fallback", help="Opt into forwarding to the real server on replay misses."),
    chaos_file: Optional[str] = typer.Option(None, "--chaos", help="Path to YAML chaos rules file."),
    db: str = typer.Option(DEFAULT_DB_PATH, "--db"),
) -> None:
    """Transparently record, replay, or chaos-test any stdio MCP server over JSON-RPC 2.0."""
    import asyncio

    from .proxy import load_chaos_yaml, run_mcp_stdio_proxy

    store = TraceStore(db)
    rules = load_chaos_yaml(chaos_file)
    asyncio.run(
        run_mcp_stdio_proxy(
            command,
            store,
            server_name=server_name,
            replay_trace_id=replay_trace_id,
            replay_mode=replay_mode,  # type: ignore[arg-type]
            allow_live_fallback=allow_live_fallback,
            chaos_rules=rules,
        )
    )


@app.command("http-proxy")
def http_proxy(
    target: str = typer.Option(..., "--target", help="Upstream base URL (e.g. https://generativelanguage.googleapis.com)."),
    port: int = typer.Option(8081, "--port"),
    host: str = typer.Option("127.0.0.1", "--host"),
    agent_name: str = typer.Option("http_proxy_agent", "--name"),
    chaos_file: Optional[str] = typer.Option(None, "--chaos", help="Path to YAML chaos rules file."),
    db: str = typer.Option(DEFAULT_DB_PATH, "--db"),
    insecure_no_auth: bool = typer.Option(
        False,
        "--insecure-no-auth",
        help="Allow binding a non-loopback host without AGENT_REPLAY_API_TOKEN (unsafe on untrusted networks).",
    ),
) -> None:
    """Start a reverse HTTP proxy recording LLM/tool traffic as scrubbed spans."""
    import os

    try:
        import uvicorn
    except ImportError:
        console.print(r'[red]Server extras not installed.[/red] Run: pip install "agentreplay-lab\[server]"')
        raise typer.Exit(code=1)

    from .proxy import create_http_proxy_app, load_chaos_yaml

    loopback = host in ("127.0.0.1", "localhost", "::1")
    has_token = bool(os.environ.get("AGENT_REPLAY_API_TOKEN"))
    allow_env = os.environ.get("AGENT_REPLAY_ALLOW_UNAUTH") == "1"
    if not loopback and not has_token and not insecure_no_auth and not allow_env:
        console.print(
            "[red]Refusing to bind non-loopback host "
            f"'{host}' without AGENT_REPLAY_API_TOKEN.[/red] "
            "Set AGENT_REPLAY_API_TOKEN or pass --insecure-no-auth (or AGENT_REPLAY_ALLOW_UNAUTH=1)."
        )
        raise typer.Exit(code=1)

    store = TraceStore(db)
    proxy_app = create_http_proxy_app(
        target,
        store,
        agent_name=agent_name,
        chaos_rules=load_chaos_yaml(chaos_file),
    )
    uvicorn.run(proxy_app, host=host, port=port)


@app.command("chaos-sweep")
def chaos_sweep_cmd(
    trace_id: str,
    db: str = typer.Option(DEFAULT_DB_PATH, "--db"),
    gemini: bool = typer.Option(False, "--gemini"),
    max_rules: int = typer.Option(8, "--max-rules"),
) -> None:
    """Preview generated chaos rules against a trace snapshot (does NOT re-run agent code)."""
    from .redteam import generate_redteam_rules

    store = TraceStore(db)
    detail = store.get_trace_detail(trace_id)
    if not detail:
        console.print(f"[red]Trace not found: {trace_id}[/red]")
        raise typer.Exit(code=1)

    suggestions = generate_redteam_rules(detail, use_gemini=gemini)[:max_rules]
    console.print(
        "[yellow]Snapshot preview only:[/yellow] agent code was NOT re-executed. "
        "Use `agentreplay run --target module:fn --replay <trace_id> --chaos rules.yaml` to test real retries."
    )
    table = Table(title=f"Chaos Snapshot Preview ({trace_id})")
    table.add_column("Fault")
    table.add_column("Target")
    table.add_column("Preview")
    table.add_column("DAG Dist", justify="right")
    table.add_column("Rationale")

    for item in suggestions:
        rule = ChaosRule.model_validate(item["rule"])
        target_span = next((s for s in detail.spans if s.name == rule.target_name), None)
        forked = fork_trace_snapshot(
            store,
            trace_id,
            fork_from_span_id=target_span.id if target_span else None,
            chaos_rules=[rule],
            version_tag=f"sweep-{rule.fault}",
        )
        d = diff_traces(store, trace_id, forked.trace.id)
        store.delete_trace(forked.trace.id)
        verdict = "error_injected" if forked.trace.status == "error" else ("output_changed" if d.output_changed else "unchanged")
        color = "red" if verdict == "error_injected" else ("yellow" if verdict == "output_changed" else "dim")
        table.add_row(rule.fault, rule.target_name, f"[{color}]{verdict}[/{color}]", str(d.dag_edit_distance), item["rationale"])
    console.print(table)


@app.command("run")
def run_external(
    target: str = typer.Option(..., "--target", help="Python callable spec `module:func` or `path/to/agent.py:func`."),
    input_json: str = typer.Option("{}", "--input", help="JSON kwargs passed to the target callable."),
    replay_trace_id: Optional[str] = typer.Option(None, "--replay", help="Replay upstream spans from a recorded trace ID."),
    fork_from: Optional[str] = typer.Option(None, "--fork-from", help="Span ID to start live execution from."),
    replay_mode: str = typer.Option("strict_hash", "--mode", help="Replay mode: strict_hash (default), step_index, or hybrid."),
    allow_live_fallback: bool = typer.Option(False, "--allow-live-fallback", help="Opt into running live tools on replay misses."),
    chaos_file: Optional[str] = typer.Option(None, "--chaos", help="Path to YAML chaos rules file."),
    version_tag: str = typer.Option("external-run", "--tag"),
    db: str = typer.Option(DEFAULT_DB_PATH, "--db"),
) -> None:
    """Execute, record, strictly replay, or live-fork ANY external Python agent (`module:func`)."""
    from .proxy import load_chaos_yaml
    from .runner import run_target_agent

    store = TraceStore(db)
    kwargs = json.loads(input_json)
    detail, _ = run_target_agent(
        target,
        store,
        kwargs=kwargs,
        version_tag=version_tag,
        replay_trace_id=replay_trace_id,
        fork_from_span_id=fork_from,
        replay_mode=replay_mode,  # type: ignore[arg-type]
        allow_live_fallback=allow_live_fallback,
        chaos_rules=load_chaos_yaml(chaos_file),
    )
    replayed = sum(1 for s in detail.spans if s.replayed_from_span_id)
    console.print(
        f"Trace [cyan]{detail.trace.id}[/cyan] status={detail.trace.status} "
        f"spans={detail.trace.span_count} (replayed={replayed}) latency={detail.trace.total_latency_ms:.1f}ms"
    )


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8000, "--port"),
    db: str = typer.Option(DEFAULT_DB_PATH, "--db"),
    reload: bool = typer.Option(False, "--reload"),
    insecure_no_auth: bool = typer.Option(
        False,
        "--insecure-no-auth",
        help="Allow binding a non-loopback host without AGENT_REPLAY_API_TOKEN (unsafe on untrusted networks).",
    ),
) -> None:
    """Start the AgentReplay FastAPI backend."""
    import os

    try:
        import uvicorn
    except ImportError:
        console.print(r'[red]Server extras not installed.[/red] Run: pip install "agentreplay-lab\[server]"')
        raise typer.Exit(code=1)

    loopback = host in ("127.0.0.1", "localhost", "::1")
    has_token = bool(os.environ.get("AGENT_REPLAY_API_TOKEN"))
    allow_env = os.environ.get("AGENT_REPLAY_ALLOW_UNAUTH") == "1"
    if not loopback and not has_token and not insecure_no_auth and not allow_env:
        console.print(
            "[red]Refusing to bind non-loopback host "
            f"'{host}' without AGENT_REPLAY_API_TOKEN.[/red] "
            "Set AGENT_REPLAY_API_TOKEN or pass --insecure-no-auth (or AGENT_REPLAY_ALLOW_UNAUTH=1)."
        )
        raise typer.Exit(code=1)

    os.environ["AGENT_REPLAY_DB"] = db
    uvicorn.run("agent_replay.api:app", host=host, port=port, reload=reload)


if __name__ == "__main__":
    app()
