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
@click.option("--mode", type=click.Choice(["fix", "review", "build", "test", "research"]), default="fix", help="What to do")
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
      agent-lab auto "research Python API security best practices" --mode research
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
        "research": {
            "name": "auto-research",
            "strategy": "adaptive",
            "system_agents": {"controller": "controller"},
            "goals": [{"type": "state_not_empty", "key": "research_complete"}],
            "stop": {"max_iterations": 5, "max_duration": 600},
            "shared_state": {"findings": [], "sources": [], "research_complete": None},
            "agents": [
                {"name": "controller", "role": "Plan the research: what to search, what sources to check, what to analyze", "mode": "report", "model": model, "effort": "medium"},
                {"name": "researcher", "role": "Search the web, fetch pages, read documentation, and collect findings. You have internet access via Bash commands: python -c \"from agent_lab.web_tools import search; print(search('your query'))\" and python -c \"from agent_lab.web_tools import fetch; print(fetch('url'))\" and python -c \"from agent_lab.web_tools import api_call; print(api_call('GET', 'url'))\"", "mode": "code", "model": model},
                {"name": "writer", "role": "Synthesize research findings into a clear, structured report. Write the report to a file.", "mode": "code", "model": model},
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


@main.command()
@click.argument("goal")
@click.option("--model", default="sonnet", help="Model for explorer")
@click.option("--work-dir", default=".", type=click.Path(exists=True))
@click.option(
    "--permission-mode",
    type=click.Choice(["default", "plan", "auto", "bypassPermissions"]),
    default="default",
)
def explore(goal, model, work_dir, permission_mode):
    """Explore ideas for a goal without executing anything.

    Proposes concrete task ideas using creative analysis.
    Does NOT create a project or execute any code.

    Examples:
      agent-lab explore "Improve API performance and reliability"
      agent-lab explore "Add user authentication to this app"
    """
    from .explorer import explore_goal as _explore

    console.print(f"\n  [bold]Exploring:[/bold] {goal}\n")
    console.print("  [dim]Analyzing codebase and generating ideas...[/dim]\n")

    ideas = _explore(
        goal,
        context={},
        work_dir=work_dir,
        model=model,
        permission_mode=permission_mode,
    )

    if not ideas:
        console.print("  [yellow]No ideas generated.[/yellow]")
        return

    console.print(f"  [bold]Ideas ({len(ideas)}):[/bold]\n")
    for i, idea in enumerate(ideas, 1):
        console.print(f"  [bold cyan]{i}. {idea['title']}[/bold cyan]")
        console.print(f"     {idea['description']}")
        if idea.get("rationale"):
            console.print(f"     [dim]Why: {idea['rationale']}[/dim]")
        adapter = idea.get("suggested_adapter_type", "code")
        console.print(f"     [dim]Adapter: {adapter}[/dim]")
        console.print()

    console.print("  [dim]To execute these ideas, use:[/dim]")
    console.print(f"  [dim]  agent-lab project start \"{goal}\" --mode hybrid[/dim]\n")


@main.group()
def project():
    """Manage multi-task projects."""
    pass


@project.command()
@click.argument("goal")
@click.option("--name", default=None, help="Project name (auto-generated if not set)")
@click.option("--model", default="sonnet", help="Model for agents")
@click.option("--work-dir", default=".", type=click.Path(exists=True))
@click.option(
    "--permission-mode",
    type=click.Choice(["default", "plan", "auto", "bypassPermissions"]),
    default="default",
)
@click.option("--yes", is_flag=True, help="Skip task confirmation")
@click.option("--budget", default=0, type=int, help="Total token budget (0=unlimited)")
@click.option("--mode", type=click.Choice(["strict", "hybrid", "explore"]), default="strict", help="Exploration mode")
def start(goal, name, model, work_dir, permission_mode, yes, budget, mode):
    """Start a new multi-task project.

    Decomposes a high-level goal into tasks and executes them sequentially.

    Examples:
      agent-lab project start "Fix failing tests and add input validation"
      agent-lab project start "Refactor auth module" --name auth-refactor
    """
    from .manager import run_project as _run_project, decompose_goal
    from .project import Project, ProjectConfig, save_project

    if not name:
        # Generate name from goal
        name = goal[:40].strip().lower()
        import re
        name = re.sub(r'[^a-z0-9]+', '-', name).strip('-')

    config = ProjectConfig(
        model=model,
        permission_mode=permission_mode,
        budget_tokens_total=budget,
        mode=mode,
    )

    proj = Project(name=name, goal=goal, work_dir=work_dir, config=config)

    console.print(f"\n  [bold]Project:[/bold] {proj.name}")
    console.print(f"  [bold]Goal:[/bold] {goal}")
    if mode != "strict":
        console.print(f"  [bold]Mode:[/bold] {mode}")
    console.print()

    # Explore-only mode: just print ideas and exit
    if mode == "explore":
        from .explorer import explore_goal as _explore
        console.print("  [dim]Exploring ideas...[/dim]")
        ideas = _explore(goal, proj.context, work_dir, model=model, permission_mode=permission_mode)
        if not ideas:
            console.print("  [yellow]No ideas generated.[/yellow]")
            return
        console.print(f"\n  [bold]Ideas ({len(ideas)}):[/bold]")
        for i, idea in enumerate(ideas, 1):
            console.print(f"\n    [bold cyan]{i}. {idea['title']}[/bold cyan]")
            console.print(f"       {idea['description']}")
            if idea.get("rationale"):
                console.print(f"       [dim]Why: {idea['rationale']}[/dim]")
            console.print(f"       [dim]Adapter: {idea.get('suggested_adapter_type', 'code')}[/dim]")
        console.print()
        return

    # For strict and hybrid: let run_project handle decomposition (hybrid runs explorer internally)
    if mode == "strict":
        console.print("  [dim]Decomposing goal into tasks...[/dim]")
        proj.tasks = decompose_goal(goal, work_dir, model=model, permission_mode=permission_mode)
        save_project(proj)

        console.print(f"\n  [bold]Tasks ({len(proj.tasks)}):[/bold]")
        for t in proj.tasks:
            deps = f" [dim](after: {', '.join(t.depends_on)})[/dim]" if t.depends_on else ""
            console.print(f"    [{t.id}] {t.title}{deps}")
        console.print()

    if not yes:
        if mode == "hybrid":
            console.print("  [dim]Hybrid mode: will explore ideas, validate, then execute.[/dim]")
        if not click.confirm("  Proceed?"):
            console.print("[dim]Aborted. Project saved — resume with: "
                         f"agent-lab project resume {proj.name}[/dim]")
            return

    _run_project(
        proj,
        on_task_start=lambda t: console.print(
            f"\n  [bold cyan]>>> Task {t.id}:[/bold cyan] {t.title}"
        ),
        on_task_done=lambda t, r: console.print(
            f"  [{'green' if r.success else 'red'}]"
            f"{'DONE' if r.success else 'FAILED'}[/] {t.title}"
        ),
        on_info=print_info,
        on_agent_start=print_agent_start,
        on_agent_done=print_agent_done,
    )

    # Final summary
    console.print(f"\n  [bold]{'='*50}[/bold]")
    console.print(f"  [bold]Project '{proj.name}': "
                 f"[{'green' if proj.status == 'completed' else 'red'}]"
                 f"{proj.status.upper()}[/][/bold]")
    for t in proj.tasks:
        status_color = "green" if t.status == "done" else "red" if t.status == "failed" else "yellow"
        mark = "v" if t.status == "done" else "x" if t.status == "failed" else "?"
        conf = ""
        if t.confidence > 0:
            conf_color = "green" if t.confidence >= 0.8 else "yellow" if t.confidence >= 0.5 else "red"
            conf = f" [{conf_color}]{t.confidence:.0%}[/]"
        cost = ""
        if t.result and t.result.tokens_used:
            cost = f" [dim](~{t.result.tokens_used:,} tokens)[/dim]"
        console.print(f"    [{status_color}]{mark}[/] {t.title}{conf}{cost}")
    console.print(f"\n  [dim]Total: ~{proj.total_tokens:,} tokens, {proj.total_duration:.1f}s[/dim]")
    console.print()


@project.command()
@click.argument("name")
@click.option("--work-dir", default=".", type=click.Path(exists=True))
def resume(name, work_dir):
    """Resume an existing project from where it left off.

    Example: agent-lab project resume auth-refactor
    """
    from .manager import run_project as _run_project
    from .project import load_project

    proj = load_project(name, work_dir)
    if not proj:
        console.print(f"[red]Project '{name}' not found[/red]")
        sys.exit(1)

    if proj.status == "completed":
        console.print(f"[green]Project '{name}' is already completed[/green]")
        return

    console.print(f"\n  [bold]Resuming project:[/bold] {proj.name}")
    console.print(f"  [bold]Goal:[/bold] {proj.goal}")
    done = sum(1 for t in proj.tasks if t.status == "done")
    console.print(f"  [bold]Progress:[/bold] {done}/{len(proj.tasks)} tasks done")
    console.print()

    _run_project(
        proj,
        on_task_start=lambda t: console.print(
            f"\n  [bold cyan]>>> Task {t.id}:[/bold cyan] {t.title}"
        ),
        on_task_done=lambda t, r: console.print(
            f"  [{'green' if r.success else 'red'}]"
            f"{'DONE' if r.success else 'FAILED'}[/] {t.title}"
        ),
        on_info=print_info,
        on_agent_start=print_agent_start,
        on_agent_done=print_agent_done,
    )

    console.print(f"\n  [bold]Project '{proj.name}': "
                 f"[{'green' if proj.status == 'completed' else 'red'}]"
                 f"{proj.status.upper()}[/][/bold]")


@project.command()
@click.argument("name", required=False)
@click.option("--work-dir", default=".", type=click.Path(exists=True))
def status(name, work_dir):
    """Show project status. If no name given, lists all projects.

    Examples:
      agent-lab project status
      agent-lab project status auth-refactor
    """
    from .project import list_projects, load_project

    if not name:
        # List all projects
        projects = list_projects(work_dir)
        if not projects:
            console.print("[dim]No projects found.[/dim]")
            return

        console.print(f"\n  [bold]Projects ({len(projects)}):[/bold]")
        for p in projects:
            status_color = (
                "green" if p["status"] == "completed"
                else "red" if p["status"] == "failed"
                else "yellow"
            )
            console.print(
                f"    [{status_color}]{p['status']:>10}[/]  "
                f"[bold]{p['name']}[/bold]  "
                f"{p['tasks_done']}/{p['tasks_total']} tasks  "
                f"[dim]{p['goal'][:50]}[/dim]"
            )
        console.print()
        return

    proj = load_project(name, work_dir)
    if not proj:
        console.print(f"[red]Project '{name}' not found[/red]")
        sys.exit(1)

    status_color = (
        "green" if proj.status == "completed"
        else "red" if proj.status == "failed"
        else "yellow"
    )
    console.print(f"\n  [bold]Project:[/bold] {proj.name}")
    console.print(f"  [bold]Status:[/bold] [{status_color}]{proj.status}[/]")
    console.print(f"  [bold]Goal:[/bold] {proj.goal}")
    console.print(f"  [bold]Created:[/bold] {proj.created_at}")
    console.print(f"  [bold]Updated:[/bold] {proj.updated_at}")

    if proj.tasks:
        console.print(f"\n  [bold]Tasks ({len(proj.tasks)}):[/bold]")
        for t in proj.tasks:
            status_color = (
                "green" if t.status == "done"
                else "red" if t.status == "failed"
                else "cyan" if t.status == "running"
                else "dim"
            )
            mark = (
                "v" if t.status == "done"
                else "x" if t.status == "failed"
                else ">" if t.status == "running"
                else "-"
            )
            summary = ""
            if t.result and t.result.summary:
                summary = f" [dim]— {t.result.summary[:60]}[/dim]"
            deps = f" [dim](after: {', '.join(t.depends_on)})[/dim]" if t.depends_on else ""
            console.print(f"    [{status_color}]{mark}[/] [{t.id}] {t.title}{deps}{summary}")

    if proj.history:
        console.print(f"\n  [bold]Executions ({len(proj.history)}):[/bold]")
        for rec in proj.history[-5:]:  # Show last 5
            met = "[green]MET[/green]" if rec.goals_met else "[red]NOT MET[/red]"
            console.print(f"    {rec.task_id} — {met} ({rec.iterations} iters, {rec.duration:.1f}s)")

    if proj.context.get("files_touched"):
        console.print(f"\n  [bold]Files touched:[/bold] {', '.join(proj.context['files_touched'][:10])}")

    console.print()


if __name__ == "__main__":
    main()
