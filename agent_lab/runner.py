"""Runs agents via Claude Code CLI."""

import json
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .models import AgentDef, TeamDef


def _sanitize_branch_name(name: str) -> str:
    """Replace any characters that are not alphanumeric, '-', or '/' with '_'."""
    return re.sub(r'[^a-zA-Z0-9\-/]', '_', name)


@dataclass
class AgentResult:
    agent_name: str
    output: str
    exit_code: int
    duration: float
    branch: Optional[str] = None
    # Observability
    start_time: Optional[float] = None
    end_time: Optional[float] = None
    retry_count: int = 0
    token_count: Optional[int] = None

    @property
    def success(self) -> bool:
        return self.exit_code == 0


# ─── Extracted helpers ───


def build_prompt(
    task: str,
    agent: AgentDef,
    context: Optional[Dict[str, str]] = None,
    shared_state: Optional[Dict] = None,
) -> str:
    """Build the prompt for an agent."""
    from .memory import build_context_from_deps

    effective_task = agent.task if agent.task else task
    parts = [f"# Task\n{effective_task}"]

    if context:
        # Use memory layer for context compression
        role_keywords = agent.role.split() if agent.context_mode == "relevant" else None
        ctx_str = build_context_from_deps(
            context,
            context_mode=agent.context_mode,
            max_context_lines=agent.max_context_lines,
            role_keywords=role_keywords,
        )
        if ctx_str:
            parts.append(ctx_str)

    # Shared state
    if shared_state is not None:
        from .state import format_state_for_prompt
        parts.append(format_state_for_prompt(shared_state))

    # Custom tools
    if agent.custom_tools:
        from .tools import load_tools_from_list, format_tools_for_prompt
        tools = load_tools_from_list(agent.custom_tools)
        tools_str = format_tools_for_prompt(tools)
        if tools_str:
            parts.append(tools_str)

    if agent.mode == "code":
        parts.append(
            "\n# Instructions\n"
            "You must make actual code changes. Read the relevant files, "
            "then edit or create files to accomplish the task. "
            "Do NOT just describe what to do — actually do it."
        )

    return "\n".join(parts)


def build_claude_command(
    agent: AgentDef,
    prompt: str,
    permission_mode: str = "default",
) -> List[str]:
    """Build the claude CLI command for an agent."""
    cmd = [
        "claude",
        "--print",
        "--system-prompt", agent.system_prompt,
        "--model", agent.model,
        "--effort", agent.effort,
        "--output-format", "text",
        "--permission-mode", permission_mode,
    ]

    effective_tools = agent.effective_tools
    if effective_tools:
        cmd.extend(["--allowed-tools", ",".join(effective_tools)])

    if agent.disallowed_tools:
        cmd.extend(["--disallowed-tools", ",".join(agent.disallowed_tools)])

    return cmd


# ─── Git helpers ───


def _git_run(cmd: str, cwd: str) -> str:
    result = subprocess.run(
        cmd, shell=True, capture_output=True, text=True, cwd=cwd
    )
    return result.stdout.strip()


def _is_git_repo(cwd: str) -> bool:
    return subprocess.run(
        ["git", "rev-parse", "--git-dir"],
        capture_output=True, cwd=cwd
    ).returncode == 0


def _create_branch(branch_name: str, cwd: str):
    branch_name = _sanitize_branch_name(branch_name)
    _git_run(f"git checkout -b {branch_name}", cwd)


def _merge_branch(branch_name: str, target: str, cwd: str, smart: bool = False) -> str:
    branch_name = _sanitize_branch_name(branch_name)
    target = _sanitize_branch_name(target)
    _git_run(f"git checkout {target}", cwd)

    if smart:
        from .smart_merge import attempt_smart_merge
        return attempt_smart_merge(branch_name, target, cwd)

    result = subprocess.run(
        ["git", "merge", branch_name, "--no-edit"],
        capture_output=True, text=True, cwd=cwd
    )
    if result.returncode != 0:
        subprocess.run(
            ["git", "merge", "--abort"],
            capture_output=True, text=True, cwd=cwd
        )
        return f"merge conflict: {result.stderr}"
    return "merged"


def _get_current_branch(cwd: str) -> str:
    return _git_run("git branch --show-current", cwd)


def _branch_has_changes(branch: str, base: str, cwd: str) -> bool:
    diff = _git_run(f"git diff {base}..{branch} --stat", cwd)
    return len(diff) > 0


# ─── Review loop ───


def _parse_review_verdict(output: str) -> str:
    """Parse PASS/FAIL from reviewer output."""
    upper = output.upper()
    for fail_kw in ["FAIL", "REJECT", "REJECTED"]:
        if fail_kw in upper:
            return "FAIL"
    for pass_kw in ["PASS", "APPROVE", "APPROVED", "LGTM"]:
        if pass_kw in upper:
            return "PASS"
    return "PASS"


def run_agent_with_review(
    agent: AgentDef,
    reviewer: AgentDef,
    task: str,
    work_dir: str,
    context: Optional[Dict[str, str]] = None,
    on_output: Optional[Callable[[str, str], None]] = None,
    permission_mode: str = "default",
    use_branch: Optional[str] = None,
    no_cache: bool = False,
    shared_state: Optional[Dict] = None,
    trace=None,
) -> AgentResult:
    """Run an agent with a review loop."""
    max_loops = agent.max_review_loops or 1
    last_result = None
    review_feedback = None

    for loop_idx in range(max_loops + 1):
        agent_context = dict(context or {})
        if review_feedback:
            agent_context["_review_feedback"] = review_feedback

        result = run_agent(
            agent=agent, task=task, work_dir=work_dir,
            context=agent_context if agent_context else None,
            on_output=on_output, permission_mode=permission_mode,
            use_branch=use_branch, no_cache=no_cache,
            shared_state=shared_state, trace=trace,
        )
        last_result = result

        if not result.success or loop_idx >= max_loops:
            break

        # Run reviewer
        review_context = {agent.name: result.output}
        review_task = agent.review_criteria or (
            f"Review the output from '{agent.name}'. "
            "If the work is satisfactory, write APPROVE. "
            "If changes are needed, write REJECT and explain what needs to change."
        )

        review_result = run_agent(
            agent=reviewer, task=review_task, work_dir=work_dir,
            context=review_context, permission_mode=permission_mode,
            no_cache=True, trace=trace,
        )

        verdict = _parse_review_verdict(review_result.output)
        if trace:
            trace.record_review(agent.name, reviewer.name, verdict, loop_idx + 1)

        if verdict == "PASS":
            break

        review_feedback = (
            f"Your previous output was reviewed by '{reviewer.name}' and REJECTED.\n"
            f"Review feedback:\n{review_result.output}\n\n"
            "Please address the feedback and try again."
        )

    return last_result


# ─── Core agent execution ───


def run_agent(
    agent: AgentDef,
    task: str,
    work_dir: str,
    context: Optional[Dict[str, str]] = None,
    on_output: Optional[Callable[[str, str], None]] = None,
    permission_mode: str = "default",
    use_branch: Optional[str] = None,
    no_cache: bool = False,
    shared_state: Optional[Dict] = None,
    trace=None,
) -> AgentResult:
    """Run a single agent via Claude Code CLI."""
    actual_cwd = work_dir
    is_git = _is_git_repo(work_dir)
    start_time = time.time()

    if use_branch and is_git:
        _create_branch(use_branch, work_dir)

    prompt = build_prompt(task, agent, context, shared_state=shared_state)
    cmd = build_claude_command(agent, prompt, permission_mode)

    if trace:
        trace.record_agent_start(
            agent.name, prompt, agent.system_prompt, agent.model,
            context=context,
        )

    # Check cache
    if not no_cache and agent.cache_ttl > 0:
        from .cache import get_cached
        cached = get_cached(
            agent.system_prompt, prompt, agent.model, agent.effort,
            ttl=agent.cache_ttl, work_dir=work_dir,
        )
        if cached is not None:
            duration = time.time() - start_time
            if on_output:
                on_output(agent.name, cached)
            result = AgentResult(
                agent_name=agent.name, output=cached, exit_code=0,
                duration=duration, branch=use_branch,
                start_time=start_time, end_time=time.time(),
                retry_count=0, token_count=len(cached) // 4,
            )
            if trace:
                trace.record_agent_done(
                    agent.name, cached, 0, duration, token_count=len(cached) // 4,
                )
            return result

    max_retries = 5
    base_wait = 30
    output = ""
    exit_code = 1
    retry_count = 0

    for attempt in range(max_retries + 1):
        try:
            result = subprocess.run(
                cmd, input=prompt, capture_output=True, text=True,
                cwd=actual_cwd, timeout=agent.timeout,
            )
            output = result.stdout.strip()
            if result.stderr.strip():
                output += f"\n[stderr]: {result.stderr.strip()}"
            exit_code = result.returncode

        except subprocess.TimeoutExpired:
            output = f"[ERROR] Agent timed out after {agent.timeout} seconds"
            exit_code = 1
        except Exception as e:
            output = f"[ERROR] {e}"
            exit_code = 1

        # Rate limit retry
        is_rate_limited = any(kw in output.lower() for kw in [
            "rate limit", "overloaded", "too many requests", "429", "529",
            "capacity", "quota exceeded", "throttl",
        ])

        if exit_code != 0 and is_rate_limited and attempt < max_retries:
            retry_count += 1
            wait_time = base_wait * (attempt + 1)
            print(f"[{agent.name}] Rate limited. Waiting {wait_time}s... ({attempt + 1}/{max_retries})")
            time.sleep(wait_time)
            continue

        break

    end_time = time.time()
    duration = end_time - start_time

    # Semantic validation + smart retry
    if exit_code == 0 and agent.validators:
        from .validation import load_validators_from_list, validate_output, build_retry_feedback
        validators = load_validators_from_list(agent.validators)
        for val_attempt in range(agent.max_validation_retries + 1):
            val_result = validate_output(output, validators)
            if val_result.valid:
                break
            if val_attempt >= agent.max_validation_retries:
                break
            # Retry with feedback
            feedback = build_retry_feedback(output, val_result)
            retry_context = dict(context or {})
            retry_context["_validation_feedback"] = feedback
            retry_prompt = build_prompt(task, agent, retry_context, shared_state=shared_state)
            try:
                retry_result = subprocess.run(
                    cmd, input=retry_prompt, capture_output=True, text=True,
                    cwd=actual_cwd, timeout=agent.timeout,
                )
                output = retry_result.stdout.strip()
                if retry_result.stderr.strip():
                    output += f"\n[stderr]: {retry_result.stderr.strip()}"
                exit_code = retry_result.returncode
                retry_count += 1
            except Exception:
                break

    # Process custom tool calls from output
    if exit_code == 0 and agent.custom_tools:
        from .tools import load_tools_from_list, extract_tool_calls, execute_tool
        tools = load_tools_from_list(agent.custom_tools)
        tool_map = {t.name: t for t in tools}
        tool_calls = extract_tool_calls(output)
        for call in tool_calls:
            tool_name = call.get("tool")
            tool_args = call.get("args", {})
            if tool_name in tool_map:
                tool_result = execute_tool(tool_map[tool_name], args=tool_args, work_dir=work_dir)
                output += f"\n\n[Tool: {tool_name}] exit={tool_result.exit_code}\n{tool_result.stdout}"
                if tool_result.stderr:
                    output += f"\n{tool_result.stderr}"
                if trace:
                    trace.record_tool_call(agent.name, tool_name, tool_args)
                    trace.record_tool_result(
                        agent.name, tool_name, tool_result.exit_code,
                        tool_result.stdout, tool_result.duration,
                    )

    # Save to cache
    if not no_cache and exit_code == 0 and agent.cache_ttl > 0:
        from .cache import save_cache
        save_cache(
            agent.system_prompt, prompt, agent.model, agent.effort,
            output, work_dir=work_dir,
        )

    # Auto-commit on branch
    if use_branch and is_git:
        _git_run("git add -A", work_dir)
        _git_run(
            f'git commit -m "agent-lab: changes by {agent.name}" --allow-empty',
            work_dir,
        )

    if on_output:
        on_output(agent.name, output)

    token_count = len(output) // 4
    if trace:
        trace.record_agent_done(
            agent.name, output, exit_code, duration,
            retry_count=retry_count, token_count=token_count,
        )

    return AgentResult(
        agent_name=agent.name, output=output, exit_code=exit_code,
        duration=duration, branch=use_branch,
        start_time=start_time, end_time=end_time,
        retry_count=retry_count, token_count=token_count,
    )


# ─── Sandbox verification ───


def _verify_agent_output(
    agent: AgentDef, task: str, work_dir: str,
    context: Optional[Dict[str, str]],
    on_output: Optional[Callable[[str, str], None]],
    permission_mode: str, use_branch: Optional[str],
    no_cache: bool, initial_result: AgentResult,
    on_info: Optional[Callable[[str], None]] = None,
    shared_state: Optional[Dict] = None,
    trace=None,
) -> AgentResult:
    """Run verify_command after agent execution, retry if it fails."""
    from .sandbox import execute_code

    if not agent.verify_command:
        return initial_result

    last_result = initial_result
    for attempt in range(agent.max_verify_retries + 1):
        if on_info:
            on_info(f"Verifying {agent.name} (attempt {attempt + 1})...")

        verify_result = execute_code(agent.verify_command, work_dir)
        if trace:
            trace.record_verify(agent.name, agent.verify_command, verify_result.exit_code, attempt + 1)

        if verify_result.exit_code == 0:
            return last_result

        if attempt >= agent.max_verify_retries:
            break

        error_context = dict(context or {})
        error_context["_verification_error"] = (
            f"Your changes failed verification.\n"
            f"Command: {agent.verify_command}\n"
            f"Exit code: {verify_result.exit_code}\n"
            f"stdout: {verify_result.stdout}\n"
            f"stderr: {verify_result.stderr}\n\n"
            f"Fix the issues and try again."
        )

        last_result = run_agent(
            agent=agent, task=task, work_dir=work_dir,
            context=error_context, on_output=on_output,
            permission_mode=permission_mode, use_branch=use_branch,
            no_cache=True, shared_state=shared_state, trace=trace,
        )

        if not last_result.success:
            break

    return last_result


# ─── Team execution ───


def run_team(
    team: TeamDef,
    on_agent_start: Optional[Callable[[str, int, int], None]] = None,
    on_agent_done: Optional[Callable[[AgentResult], None]] = None,
    on_info: Optional[Callable[[str], None]] = None,
    permission_mode: str = "default",
    no_cache: bool = False,
) -> List[AgentResult]:
    """Run a full team, respecting dependency order."""
    from .state import create_initial_state, extract_state_patch, apply_patch
    from .scheduler import BudgetTracker, sort_wave_by_priority, suggest_model_for_budget
    from .trace import ExecutionTrace

    work_dir = str(Path(team.work_dir).resolve())

    # Initialize shared state
    shared_state = create_initial_state(team.shared_state) if team.shared_state is not None else None

    # Initialize budget tracker
    budget = BudgetTracker(budget_tokens=team.budget_tokens)

    # Initialize execution trace
    trace = ExecutionTrace(team.name, work_dir)

    waves = team.execution_order()
    results: Dict[str, AgentResult] = {}
    all_results: List[AgentResult] = []

    is_git = _is_git_repo(work_dir)
    base_branch = _get_current_branch(work_dir) if is_git else None

    for wave_idx, wave in enumerate(waves):
        # Sort wave by priority
        wave = sort_wave_by_priority(wave)

        coders_in_wave = [a for a in wave if a.mode == "code"]
        need_branches = len(coders_in_wave) > 1 and is_git

        if need_branches and on_info:
            on_info(f"Wave {wave_idx+1}: {len(coders_in_wave)} code agents in parallel — using git branches")

        with ThreadPoolExecutor(max_workers=len(wave)) as pool:
            futures = {}

            for agent in wave:
                # Budget check
                if budget.over_budget:
                    if on_info:
                        on_info(f"Budget exhausted, skipping {agent.name}")
                    continue

                # Model downgrade suggestion
                suggested_model = suggest_model_for_budget(agent, budget)
                if suggested_model != agent.model and on_info:
                    on_info(f"Budget: downgrading {agent.name} from {agent.model} to {suggested_model}")
                    agent.model = suggested_model

                if on_agent_start:
                    on_agent_start(agent.name, wave_idx + 1, len(waves))

                context = {}
                for dep_name in (agent.depends_on or []):
                    if dep_name in results and results[dep_name].success:
                        context[dep_name] = results[dep_name].output

                branch = None
                if need_branches and agent.mode == "code":
                    branch = f"agent-lab/{team.name}/{agent.name}"
                    _git_run(f"git checkout {base_branch}", work_dir)

                if agent.review_by and agent.max_review_loops > 0:
                    reviewer = team.get_agent(agent.review_by)
                    if reviewer:
                        future = pool.submit(
                            run_agent_with_review,
                            agent=agent, reviewer=reviewer, task=team.task,
                            work_dir=work_dir, context=context if context else None,
                            permission_mode=permission_mode, use_branch=branch,
                            no_cache=no_cache, shared_state=shared_state, trace=trace,
                        )
                    else:
                        future = pool.submit(
                            run_agent, agent=agent, task=team.task,
                            work_dir=work_dir, context=context if context else None,
                            permission_mode=permission_mode, use_branch=branch,
                            no_cache=no_cache, shared_state=shared_state, trace=trace,
                        )
                else:
                    future = pool.submit(
                        run_agent, agent=agent, task=team.task,
                        work_dir=work_dir, context=context if context else None,
                        permission_mode=permission_mode, use_branch=branch,
                        no_cache=no_cache, shared_state=shared_state, trace=trace,
                    )
                futures[future] = agent.name

            for future in as_completed(futures):
                result = future.result()

                # Sandbox verification
                if result.success and result.agent_name:
                    agent_def = team.get_agent(result.agent_name)
                    if agent_def and agent_def.verify_command:
                        ctx = {}
                        for dep_name in (agent_def.depends_on or []):
                            if dep_name in results and results[dep_name].success:
                                ctx[dep_name] = results[dep_name].output
                        result = _verify_agent_output(
                            agent=agent_def, task=team.task, work_dir=work_dir,
                            context=ctx if ctx else None, on_output=None,
                            permission_mode=permission_mode, use_branch=result.branch,
                            no_cache=no_cache, initial_result=result, on_info=on_info,
                            shared_state=shared_state, trace=trace,
                        )

                # Extract and apply state patches
                if shared_state is not None and result.success:
                    patch = extract_state_patch(result.output)
                    if patch:
                        shared_state = apply_patch(shared_state, patch)
                        trace.record_state_patch(result.agent_name, patch, shared_state)

                # Track budget
                if result.token_count:
                    budget.record(result.token_count, team.get_agent(result.agent_name).model if team.get_agent(result.agent_name) else "sonnet")

                results[result.agent_name] = result
                all_results.append(result)

                if on_agent_done:
                    on_agent_done(result)

        # Merge branches
        if need_branches and is_git:
            _git_run(f"git checkout {base_branch}", work_dir)
            for result in all_results:
                if result.branch and result.success:
                    merge_status = _merge_branch(
                        result.branch, base_branch, work_dir,
                        smart=team.smart_merge,
                    )
                    if on_info:
                        on_info(f"  Merged {result.branch}: {merge_status}")

        # Dynamic dependencies
        if team.allow_dynamic_deps:
            from .directives import parse_directives

            dynamic_to_activate = []
            for r in all_results[-len(wave):]:
                if r.success:
                    directive = parse_directives(r.output)
                    if directive:
                        for agent_name in directive.activate:
                            dyn_agent = team.get_agent(agent_name)
                            if dyn_agent and dyn_agent.dynamic and agent_name not in results:
                                dynamic_to_activate.append(dyn_agent)
                                if directive.context:
                                    for k, v in directive.context.items():
                                        results[f"_directive_{k}"] = AgentResult(
                                            agent_name=f"_directive_{k}",
                                            output=v, exit_code=0, duration=0,
                                        )

            if dynamic_to_activate:
                if on_info:
                    names = ", ".join(a.name for a in dynamic_to_activate)
                    on_info(f"Dynamic activation: {names}")

                dyn_wave_idx = len(waves)
                with ThreadPoolExecutor(max_workers=len(dynamic_to_activate)) as dyn_pool:
                    dyn_futures = {}
                    for dyn_agent in dynamic_to_activate:
                        if on_agent_start:
                            on_agent_start(dyn_agent.name, dyn_wave_idx + 1, dyn_wave_idx + 1)
                        dyn_context = {}
                        for dep_name in (dyn_agent.depends_on or []):
                            if dep_name in results and results[dep_name].success:
                                dyn_context[dep_name] = results[dep_name].output
                        future = dyn_pool.submit(
                            run_agent, agent=dyn_agent, task=team.task,
                            work_dir=work_dir,
                            context=dyn_context if dyn_context else None,
                            permission_mode=permission_mode, no_cache=no_cache,
                            shared_state=shared_state, trace=trace,
                        )
                        dyn_futures[future] = dyn_agent.name

                    for future in as_completed(dyn_futures):
                        dyn_result = future.result()
                        # State patch from dynamic agents
                        if shared_state is not None and dyn_result.success:
                            patch = extract_state_patch(dyn_result.output)
                            if patch:
                                shared_state = apply_patch(shared_state, patch)
                                trace.record_state_patch(dyn_result.agent_name, patch, shared_state)
                        if dyn_result.token_count:
                            budget.record(dyn_result.token_count)
                        results[dyn_result.agent_name] = dyn_result
                        all_results.append(dyn_result)
                        if on_agent_done:
                            on_agent_done(dyn_result)

    # Record budget summary and finalize trace
    trace.record_budget(budget.summary())
    trace.finalize()

    if on_info:
        on_info(f"Trace saved: {trace.path}")
        if budget.budget_tokens > 0:
            on_info(f"Budget: {budget.used_tokens}/{budget.budget_tokens} tokens, cost={budget.cost_units:.1f} units")

    return all_results
