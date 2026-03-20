"""Rich terminal display for agent execution."""

from typing import List

from rich.console import Console
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .runner import AgentResult

console = Console()


def print_header(team_name: str, task: str, agent_count: int):
    console.print()
    console.print(
        Panel(
            f"[bold]{team_name}[/bold]\n\n"
            f"[dim]Task:[/dim] {task}\n"
            f"[dim]Agents:[/dim] {agent_count}",
            title="Agent Lab",
            border_style="blue",
        )
    )
    console.print()


def print_agent_start(name: str, wave: int, total_waves: int):
    console.print(
        f"  [cyan]>[/cyan] [bold]{name}[/bold] "
        f"[dim](wave {wave}/{total_waves})[/dim] running..."
    )


def print_agent_done(result: AgentResult):
    status = "[green]OK[/green]" if result.success else "[red]FAIL[/red]"
    branch_info = f" [dim]branch:{result.branch}[/dim]" if result.branch else ""
    retry_info = f" [yellow]retries:{result.retry_count}[/yellow]" if result.retry_count > 0 else ""
    token_info = f" [dim]~{result.token_count}tok[/dim]" if result.token_count else ""
    console.print(
        f"  [cyan]<[/cyan] [bold]{result.agent_name}[/bold] "
        f"{status} [dim]({result.duration:.1f}s)[/dim]{retry_info}{token_info}{branch_info}"
    )


def print_info(message: str):
    console.print(f"  [yellow]i[/yellow] {message}")


def print_results(results: List[AgentResult], verbose: bool = False):
    console.print()
    console.rule("[bold]Results[/bold]")
    console.print()

    for result in results:
        status = "[green]OK[/green]" if result.success else "[red]FAIL[/red]"
        title = f"{result.agent_name} {status} ({result.duration:.1f}s)"

        if verbose:
            console.print(Panel(result.output, title=title, border_style="dim"))
        else:
            # Show first 20 lines
            lines = result.output.split("\n")
            preview = "\n".join(lines[:20])
            if len(lines) > 20:
                preview += f"\n[dim]... ({len(lines) - 20} more lines)[/dim]"
            console.print(Panel(preview, title=title, border_style="dim"))

    console.print()


def print_summary(results: List[AgentResult]):
    total = len(results)
    ok = sum(1 for r in results if r.success)
    failed = total - ok
    total_time = sum(r.duration for r in results)

    table = Table(show_header=False, box=None, padding=(0, 2))
    table.add_column(style="dim")
    table.add_column()
    total_tokens = sum(r.token_count or 0 for r in results)
    total_retries = sum(r.retry_count for r in results)

    table.add_row("Agents", f"{ok}/{total} succeeded")
    if failed:
        table.add_row("Failed", ", ".join(r.agent_name for r in results if not r.success))
    table.add_row("Total time", f"{total_time:.1f}s")
    if total_tokens > 0:
        table.add_row("Est. tokens", f"~{total_tokens:,}")
    if total_retries > 0:
        table.add_row("Retries", str(total_retries))

    console.print(Panel(table, title="Summary", border_style="green" if not failed else "red"))
    console.print()
