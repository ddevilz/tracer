"""cli.py — tracer CLI entry point.

Usage: tracer [REPO] [OPTIONS]
  tracer                        # analyze cwd, HEAD vs working tree
  tracer /path/to/repo          # analyze specific repo
  tracer --diff changes.diff    # analyze a saved diff file
  tracer --dry-run              # print Jira comment, don't post
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from dotenv import load_dotenv
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from tracer.pipeline import run

# Load .env from cwd (and parent dirs) AND from the Tracer project root, so the
# GROQ/JIRA keys are picked up no matter which repo you run `tracer` from.
load_dotenv()                                             # cwd upward
load_dotenv(Path(__file__).resolve().parents[2] / ".env")  # tracer/.env

# Single-command Typer app — no subcommand routing.
app = typer.Typer(
    help="Tracer — deterministic regression scoping. git diff → Jira risk comment.",
    add_completion=False,
    no_args_is_help=False,
)
console = Console()


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    repo: Annotated[Path, typer.Argument(help="Path to the git repo")] = Path("."),
    diff: Annotated[Path | None, typer.Option("--diff", "-d", help="Path to a .diff file")] = None,
    base: Annotated[str, typer.Option("--base", help="Git base ref for diff")] = "HEAD",
    head: Annotated[str, typer.Option("--head", help="Git head ref (empty=working tree)")] = "",
    ticket: Annotated[str | None, typer.Option("--ticket", "-t", help="Jira ticket ID e.g. PROJ-123")] = None,  # noqa: E501
    tests: Annotated[str | None, typer.Option("--tests", help="Comma-separated tests")] = None,
    db: Annotated[Path | None, typer.Option("--db", help="Override Loom DB path")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Print comment, don't post")] = False,
    reindex: Annotated[bool, typer.Option("--reindex", help="Rebuild the Loom graph before analyzing")] = False,  # noqa: E501
) -> None:
    if ctx.invoked_subcommand is not None:
        return

    test_descriptions = [t.strip() for t in tests.split(",")] if tests else None

    console.print(f"[bold]Tracer[/bold] analyzing [cyan]{repo.resolve()}[/cyan]...")

    def _on_index(did_index: bool, ncount: int) -> None:
        if did_index:
            console.print(f"[dim]Built Loom graph: {ncount} symbols indexed.[/dim]")
        else:
            console.print(f"[dim]Using existing Loom graph ({ncount} symbols). "
                          f"--reindex to refresh.[/dim]")

    report = run(
        repo,
        diff_file=diff,
        git_base=base,
        git_head=head,
        reindex=reindex,
        on_index=_on_index,
        test_descriptions=test_descriptions,
        db_path=db,
    )

    if report.raw_error:
        console.print(f"[red]✗ git error:[/red] {report.raw_error}")
        console.print("[dim]This is NOT a clean diff — check the base ref / repo path.[/dim]")
        raise typer.Exit(2)

    if not report.risk_rows:
        console.print(f"[green]✓[/green] {report.diff_summary} — no risk signals found.")
        return

    # Risk table
    table = Table(title=f"Risk Report — {report.diff_summary}", show_lines=True)
    table.add_column("Risk", width=8)
    table.add_column("Symbol", style="bold")
    table.add_column("Path", style="dim")
    table.add_column("Hops", width=5)
    table.add_column("Reasons")

    level_color = {"HIGH": "red", "MEDIUM": "yellow", "LOW": "green"}
    for row in report.risk_rows:
        color = level_color.get(row.risk.value, "white")
        symbol_cell = row.symbol_name
        if row.recurrence:
            symbol_cell = f"[magenta]↻[/magenta] {row.symbol_name}"
        table.add_row(
            f"[{color}]{row.risk.value}[/{color}]",
            symbol_cell,
            row.path,
            str(row.hops_from_change),
            "; ".join(row.reasons) or "—",
        )
    console.print(table)

    if any(r.recurrence for r in report.risk_rows):
        console.print("[magenta]↻ = recurrence[/magenta] — touches previously-fixed code")

    if report.affected_features:
        console.print("\n[bold]Features to test[/bold] (screens reachable from this change):")
        for f in report.affected_features:
            reach = "changed directly" if f.hops == 0 else f"via {f.hops} hop(s)"
            console.print(f"  [cyan]•[/cyan] {f.label} [dim]({reach})[/dim]")

    if report.fuzzy_links:
        console.print("\n[bold]AI-suggested test mappings[/bold] (confirm before use):")
        for fl in report.fuzzy_links:
            console.print(
                f'  [yellow]?[/yellow] "{fl.test_description}" → '
                f"[cyan]{fl.suggested_symbol}[/cyan] "
                f"({fl.confidence:.0%}) — {fl.reasoning}"
            )

    if not ticket and not dry_run:
        console.print("\n[dim]No --ticket given. Add --ticket PROJ-123 or --dry-run.[/dim]")
        return

    from tracer.ai.narrator import narrate
    comment = narrate(report)

    if dry_run:
        console.print(Panel(comment, title="Jira comment (dry run)", border_style="blue"))
        return

    try:
        from tracer.jira.client import JiraClient
        client = JiraClient()
        url = client.post_comment(ticket, comment)
        console.print(f"\n[green]✓[/green] Comment posted: {url}")
    except KeyError as e:
        console.print(f"[red]Missing env var: {e}[/red] — set JIRA_URL, JIRA_EMAIL, JIRA_API_TOKEN")
        raise typer.Exit(1) from e


if __name__ == "__main__":
    app()
