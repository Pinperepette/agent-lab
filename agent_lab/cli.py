"""CLI entry point for Agent Lab."""

import sys
from pathlib import Path

import click

from . import __version__
from .display import (
    console,
    print_agent_done,
    print_agent_start,
    print_header,
    print_info,
    print_results,
    print_summary,
)
from .models import AgentDef, TeamDef, load_team
from .runner import run_agent, run_team
from .runtime import run_team_adaptive


@click.group()
@click.version_option(__version__)
def main():
    """Agent Lab - Experiment with Claude Code agent teams."""
    pass


@main.command()
@click.argument("team_file", type=click.Path(exists=True))
@click.option("-v", "--verbose", is_flag=True, help="Show full agent output")
@click.option(
    "--permission-mode",
    type=click.Choice(["default", "plan", "auto", "bypassPermissions"]),
    default="default",
    help="Permission mode for Claude Code",
)
@click.option("--work-dir", type=click.Path(exists=True), help="Override working directory")
@click.option("--no-cache", is_flag=True, help="Disable response cache")
def run(team_file, verbose, permission_mode, work_dir, no_cache):
    """Run a team of agents from a YAML definition."""
    team = load_team(team_file)

    if work_dir:
        team.work_dir = work_dir

    print_header(team.name, team.task, len(team.agents))

    if team.strategy == "adaptive":
        console.print(f"  [bold magenta]Adaptive runtime[/bold magenta] — goal-driven loop")
        if team.goals:
            console.print(f"  Goals: {len(team.goals)}")
        if team.system_agents:
            for role, name in team.system_agents.items():
                console.print(f"  {role}: [bold]{name}[/bold]")
        console.print()

        results = run_team_adaptive(
            team,
            on_agent_start=print_agent_start,
            on_agent_done=print_agent_done,
            on_info=print_info,
            permission_mode=permission_mode,
            no_cache=no_cache,
        )
    else:
        # Show execution plan for pipeline/orchestrated
        waves = team.execution_order()
        for i, wave in enumerate(waves):
            names = ", ".join(a.name for a in wave)
            parallel = " [dim](parallel)[/dim]" if len(wave) > 1 else ""
            console.print(f"  Wave {i+1}: [bold]{names}[/bold]{parallel}")
        console.print()

        results = run_team(
            team,
            on_agent_start=print_agent_start,
            on_agent_done=print_agent_done,
            on_info=print_info,
            permission_mode=permission_mode,
            no_cache=no_cache,
        )

    print_results(results, verbose=verbose)
    print_summary(results)


@main.command()
@click.argument("role")
@click.argument("task")
@click.option("--model", default="sonnet", help="Model to use")
@click.option("--name", default="solo-agent", help="Agent name")
@click.option(
    "--permission-mode",
    type=click.Choice(["default", "plan", "auto", "bypassPermissions"]),
    default="default",
)
@click.option("--no-cache", is_flag=True, help="Disable response cache")
def solo(role, task, model, name, permission_mode, no_cache):
    """Run a single agent quickly without a YAML file.

    Example: agent-lab solo "security expert" "Review ./src for vulnerabilities"
    """
    agent = AgentDef(name=name, role=role, model=model)

    console.print(f"\n  [cyan]>[/cyan] [bold]{name}[/bold] ({role}) running...\n")

    result = run_agent(
        agent=agent,
        task=task,
        work_dir=".",
        permission_mode=permission_mode,
        no_cache=no_cache,
    )

    status = "[green]OK[/green]" if result.success else "[red]FAIL[/red]"
    console.print(f"  [cyan]<[/cyan] {status} [dim]({result.duration:.1f}s)[/dim]\n")
    console.print(result.output)
    console.print()


@main.command()
@click.argument("team_file", type=click.Path(exists=True))
def validate(team_file):
    """Validate a team YAML file."""
    try:
        team = load_team(team_file)
    except Exception as e:
        console.print(f"[red]Invalid:[/red] {e}")
        sys.exit(1)

    console.print(f"[green]Valid![/green] Team '{team.name}' with {len(team.agents)} agents:")
    for agent in team.agents:
        deps = f" [dim](depends: {', '.join(agent.depends_on)})[/dim]" if agent.depends_on else ""
        mode_tag = "[green]code[/green]" if agent.mode == "code" else "[blue]report[/blue]"
        console.print(f"  - {agent.name} [{agent.model}] {mode_tag}{deps}")

    waves = team.execution_order()
    console.print(f"\nExecution: {len(waves)} wave(s)")
    for i, wave in enumerate(waves):
        names = ", ".join(a.name for a in wave)
        console.print(f"  Wave {i+1}: {names}")


@main.command()
def init():
    """Create a sample team YAML file."""
    sample = Path("team.yaml")
    if sample.exists():
        console.print("[yellow]team.yaml already exists[/yellow]")
        sys.exit(1)

    sample.write_text(
        """name: "my-team"
task: "Describe your task here"
work_dir: "."

# mode: "code" = agent edits files, "report" = agent only analyzes
agents:
  - name: planner
    role: "Analyze the task and create a detailed plan"
    mode: report
    model: sonnet

  - name: developer
    role: "Implement the plan by writing actual code"
    mode: code
    model: sonnet
    depends_on: [planner]

  - name: reviewer
    role: "Review the code, fix issues, add tests"
    mode: code
    model: sonnet
    depends_on: [developer]
"""
    )
    console.print("[green]Created team.yaml[/green] - edit it and run with: agent-lab run team.yaml")


@main.command()
@click.argument("config_file", type=click.Path(exists=True))
@click.argument("task")
@click.option("--work-dir", default=".", type=click.Path(exists=True))
@click.option("--permission-mode", default="default")
def worker(config_file, task, work_dir, permission_mode):
    """Run a single worker agent from a JSON config (used by orchestrator).

    This command is called internally by the orchestrator agent.
    """
    import json
    with open(config_file) as f:
        cfg = json.load(f)

    agent = AgentDef(
        name=cfg["name"],
        role=cfg["role"],
        task=cfg.get("task"),
        mode=cfg.get("mode", "code"),
        model=cfg.get("model", "sonnet"),
        allowed_tools=cfg.get("allowed_tools"),
        effort=cfg.get("effort", "high"),
    )

    result = run_agent(
        agent=agent,
        task=task,
        work_dir=work_dir,
        permission_mode=permission_mode,
    )

    # Output only the result — orchestrator reads this
    print(result.output)
    sys.exit(result.exit_code)


@main.command()
@click.argument("task")
@click.option("--mode", type=click.Choice(["fix", "review", "build", "test"]), default="fix", help="What to do")
@click.option("--model", default="sonnet", help="Model for workers")
@click.option(
    "--permission-mode",
    type=click.Choice(["default", "plan", "auto", "bypassPermissions"]),
    default="default",
)
def auto(task, mode, model, permission_mode):
    """Zero-config adaptive run. Just describe what you want.

    Examples:
      agent-lab auto "fix the failing tests"
      agent-lab auto "add input validation to the API" --mode build
      agent-lab auto "review this codebase for security issues" --mode review
    """
    from .runtime import run_team_adaptive

    templates = {
        "fix": {
            "name": "auto-fix",
            "strategy": "adaptive",
            "system_agents": {"controller": "controller"},
            "goals": [{"type": "state_equals", "key": "fixed", "value": True}],
            "stop": {"max_iterations": 3, "max_duration": 300},
            "shared_state": {"fixed": None, "files_modified": [], "issues": []},
            "agents": [
                {"name": "controller", "role": "Decide which worker to run next to fix the issue", "mode": "report", "model": model, "effort": "low"},
                {"name": "fixer", "role": "Read the code, find the bug, fix it. Run the tests to verify.", "mode": "code", "model": model},
            ],
        },
        "review": {
            "name": "auto-review",
            "strategy": "adaptive",
            "system_agents": {"controller": "controller"},
            "goals": [{"type": "state_not_empty", "key": "review_complete"}],
            "stop": {"max_iterations": 3, "max_duration": 300},
            "shared_state": {"findings": [], "risk_level": "unknown", "review_complete": None},
            "agents": [
                {"name": "controller", "role": "Coordinate the review, decide what to check", "mode": "report", "model": model, "effort": "medium"},
                {"name": "security", "role": "Find security vulnerabilities", "mode": "report", "model": model},
                {"name": "quality", "role": "Check code quality and best practices", "mode": "report", "model": model},
                {"name": "performance", "role": "Find performance issues", "mode": "report", "model": model},
            ],
        },
        "build": {
            "name": "auto-build",
            "strategy": "adaptive",
            "system_agents": {"controller": "controller"},
            "goals": [
                {"type": "state_equals", "key": "done", "value": True},
            ],
            "stop": {"max_iterations": 4, "max_duration": 600},
            "shared_state": {"done": None, "files_modified": [], "issues": []},
            "agents": [
                {"name": "controller", "role": "Coordinate: first plan, then implement, then verify", "mode": "report", "model": model, "effort": "low"},
                {"name": "developer", "role": "Implement the solution. Read existing code first, then make changes.", "mode": "code", "model": model},
                {"name": "tester", "role": "Write tests and verify the implementation works correctly", "mode": "code", "model": model},
            ],
        },
        "test": {
            "name": "auto-test",
            "strategy": "adaptive",
            "system_agents": {"controller": "controller"},
            "goals": [{"type": "state_equals", "key": "tests_passed", "value": True}],
            "stop": {"max_iterations": 3, "max_duration": 300},
            "shared_state": {"tests_passed": None, "issues": []},
            "agents": [
                {"name": "controller", "role": "Decide what tests to write and run", "mode": "report", "model": model, "effort": "low"},
                {"name": "test-writer", "role": "Write and run tests, fix any failures", "mode": "code", "model": model},
            ],
        },
    }

    template = templates[mode]
    team = TeamDef(
        name=template["name"],
        task=task,
        agents=[AgentDef(**a) for a in template["agents"]],
        work_dir=".",
        strategy="adaptive",
        system_agents=template.get("system_agents"),
        goals=template.get("goals"),
        stop=template.get("stop"),
        shared_state=template.get("shared_state"),
    )

    print_header(team.name, task, len(team.agents))
    console.print(f"  [bold magenta]Auto mode: {mode}[/bold magenta]")
    console.print()

    results = run_team_adaptive(
        team,
        on_agent_start=print_agent_start,
        on_agent_done=print_agent_done,
        on_info=print_info,
        permission_mode=permission_mode,
    )

    print_results(results, verbose=False)
    print_summary(results)


@main.command()
@click.option("--work-dir", default=".", type=click.Path(exists=True))
@click.option("--compare", is_flag=True, help="Compare all runs")
def metrics(work_dir, compare):
    """View run metrics and quality data.

    Shows performance data across runs: success rates, costs, agent reliability.
    """
    from .metrics import load_metrics, compare_runs

    runs = load_metrics(work_dir)
    if not runs:
        console.print("[dim]No metrics found. Run with strategy=adaptive to generate.[/dim]")
        return

    if compare:
        console.print(compare_runs(runs))
    else:
        # Show latest
        latest = runs[0]
        console.print(f"\n[bold]Latest run:[/bold] {latest.get('run_id', '?')}")
        console.print(f"  Team: {latest.get('team_name', '?')} ({latest.get('strategy', '?')})")
        result = "GOALS MET" if latest.get("goals_met") else "INCOMPLETE"
        console.print(f"  Result: [{'green' if latest.get('goals_met') else 'red'}]{result}[/]")
        console.print(f"  Iterations: {latest.get('total_iterations', '?')}")
        console.print(f"  Agents: {latest.get('agent_successes', 0)}/{latest.get('total_agent_runs', 0)} "
                      f"({latest.get('success_rate', 0):.0%})")
        console.print(f"  Tokens: ~{latest.get('total_tokens', 0):,}")
        console.print(f"  Duration: {latest.get('total_duration', 0):.1f}s")
        console.print(f"\n[dim]{len(runs)} total runs. Use --compare for comparison.[/dim]")


@main.command()
@click.argument("trace_file", type=click.Path(exists=True))
@click.option("--step", is_flag=True, help="Interactive step-by-step replay")
def replay(trace_file, step):
    """Replay an execution trace for debugging.

    Example: agent-lab replay .agent-lab-traces/20260319_143000_000000.jsonl
    """
    from .trace import load_trace, print_trace_summary, replay_trace_step_by_step

    entries = load_trace(trace_file)
    if not entries:
        console.print("[red]Empty or invalid trace file[/red]")
        sys.exit(1)

    if step:
        replay_trace_step_by_step(entries)
    else:
        print_trace_summary(entries)


@main.command()
@click.option("--port", default=8420, help="Port to run on")
@click.option("--teams-dir", default=".", type=click.Path(exists=True), help="Directory with YAML team files")
@click.option("--host", default="127.0.0.1", help="Host to bind to")
def web(port, teams_dir, host):
    """Start the web UI."""
    try:
        import uvicorn
    except ImportError:
        console.print("[red]Missing dependencies.[/red] Install with: pip install 'agent-lab[web]'")
        sys.exit(1)

    from .web.app import create_app

    app = create_app(teams_dir=teams_dir)
    console.print(f"[bold]Agent Lab Web UI[/bold] at http://{host}:{port}")
    console.print(f"Teams dir: {Path(teams_dir).resolve()}")
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
