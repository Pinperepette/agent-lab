"""Async runner that streams agent output over WebSocket."""

import asyncio
import json
import logging
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Awaitable, Callable, Dict, List, Optional

from ..models import AgentDef, TeamDef
from ..runner import AgentResult, build_prompt, build_claude_command

logger = logging.getLogger("agent-lab")


def _sanitize_branch_name(name: str) -> str:
    """Replace any characters that are not alphanumeric, '-', or '/' with '_'."""
    return re.sub(r'[^a-zA-Z0-9\-/]', '_', name)


async def _git_run(cmd: str, cwd: str) -> str:
    """Run a git command. The cmd string is split into args for safe exec."""
    import shlex
    args = shlex.split(cmd)
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=cwd,
    )
    stdout, _ = await proc.communicate()
    return stdout.decode().strip()


async def _is_git_repo(cwd: str) -> bool:
    proc = await asyncio.create_subprocess_exec(
        "git", "rev-parse", "--git-dir",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=cwd,
    )
    await proc.communicate()
    return proc.returncode == 0


async def run_agent_streaming(
    agent: AgentDef,
    task: str,
    work_dir: str,
    context: Optional[Dict[str, str]] = None,
    permission_mode: str = "default",
    use_branch: Optional[str] = None,
    on_line: Optional[Callable[[str, str], Awaitable[None]]] = None,
    active_processes: Optional[List] = None,
    no_cache: bool = False,
    shared_state: Optional[dict] = None,
) -> AgentResult:
    """Run a single agent with line-by-line output streaming."""
    is_git = await _is_git_repo(work_dir)
    start_time = time.time()

    if use_branch:
        use_branch = _sanitize_branch_name(use_branch)

    if use_branch and is_git:
        await _git_run(f"git checkout -b {use_branch}", work_dir)

    prompt = build_prompt(task, agent, context, shared_state=shared_state)
    cmd = build_claude_command(agent, prompt, permission_mode)

    # Check cache
    if not no_cache and agent.cache_ttl > 0:
        from ..cache import get_cached
        cached = get_cached(
            agent.system_prompt, prompt, agent.model, agent.effort,
            ttl=agent.cache_ttl, work_dir=work_dir,
        )
        if cached is not None:
            if on_line:
                for line in cached.split("\n"):
                    await on_line(agent.name, line)
            return AgentResult(
                agent_name=agent.name,
                output=cached,
                exit_code=0,
                duration=time.time() - start_time,
                branch=use_branch,
                start_time=start_time,
                end_time=time.time(),
                retry_count=0,
                token_count=len(cached) // 4,
            )

    max_retries = 5
    base_wait = 30  # seconds

    output_lines = []
    exit_code = 1
    retry_count = 0

    for attempt in range(max_retries + 1):
        output_lines = []

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=work_dir,
            )

            if active_processes is not None:
                active_processes.append(proc)

            proc.stdin.write(prompt.encode())
            await proc.stdin.drain()
            proc.stdin.close()

            async def read_stream(stream, prefix=""):
                while True:
                    line = await stream.readline()
                    if not line:
                        break
                    decoded = line.decode().rstrip("\n")
                    output_lines.append(prefix + decoded)
                    if on_line:
                        await on_line(agent.name, prefix + decoded)

            await asyncio.gather(
                read_stream(proc.stdout),
                read_stream(proc.stderr, "[stderr] "),
            )

            await proc.wait()
            exit_code = proc.returncode

            if active_processes is not None and proc in active_processes:
                active_processes.remove(proc)

        except asyncio.TimeoutError:
            output_lines.append("[ERROR] Agent timed out")
            logger.error("Agent timed out: %s", agent.name)
            exit_code = 1
        except Exception as e:
            output_lines.append(f"[ERROR] {e}")
            logger.error("Agent error: %s error=%s", agent.name, e)
            exit_code = 1

        # Check for rate limit / overloaded errors
        full_output = "\n".join(output_lines).lower()
        is_rate_limited = any(kw in full_output for kw in [
            "rate limit", "overloaded", "too many requests", "429", "529",
            "capacity", "quota exceeded", "throttl",
        ])

        if exit_code != 0 and is_rate_limited and attempt < max_retries:
            retry_count += 1
            wait_time = base_wait * (attempt + 1)
            wait_msg = f"[rate limit] Waiting {wait_time}s before retry ({attempt + 1}/{max_retries})..."
            logger.warning("Rate limit for agent %s, retry %d/%d in %ds", agent.name, attempt + 1, max_retries, wait_time)
            output_lines.append(wait_msg)
            if on_line:
                await on_line(agent.name, wait_msg)
            await asyncio.sleep(wait_time)
            continue

        break  # success or non-retryable error

    end_time = time.time()
    duration = end_time - start_time
    output = "\n".join(output_lines)

    # Save to cache if successful
    if not no_cache and exit_code == 0 and agent.cache_ttl > 0:
        from ..cache import save_cache
        save_cache(
            agent.system_prompt, prompt, agent.model, agent.effort,
            output, work_dir=work_dir,
        )

    if use_branch and is_git:
        await _git_run("git add -A", work_dir)
        await _git_run(
            f'git commit -m "agent-lab: changes by {agent.name}" --allow-empty',
            work_dir,
        )

    return AgentResult(
        agent_name=agent.name,
        output=output,
        exit_code=exit_code,
        duration=duration,
        branch=use_branch,
        start_time=start_time,
        end_time=end_time,
        retry_count=retry_count,
        token_count=len(output) // 4,
    )


# ─── Review loop (async) ───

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


async def run_agent_with_review_streaming(
    agent: AgentDef,
    reviewer: AgentDef,
    task: str,
    work_dir: str,
    context: Optional[Dict[str, str]] = None,
    permission_mode: str = "default",
    use_branch: Optional[str] = None,
    on_line: Optional[Callable[[str, str], Awaitable[None]]] = None,
    on_event: Optional[Callable[[dict], Awaitable[None]]] = None,
    active_processes: Optional[List] = None,
    no_cache: bool = False,
) -> AgentResult:
    """Run agent with review loop, streaming."""
    max_loops = agent.max_review_loops or 1
    last_result = None
    review_feedback = None

    for loop_idx in range(max_loops + 1):
        agent_context = dict(context or {})
        if review_feedback:
            agent_context["_review_feedback"] = review_feedback

        result = await run_agent_streaming(
            agent=agent,
            task=task,
            work_dir=work_dir,
            context=agent_context if agent_context else None,
            permission_mode=permission_mode,
            use_branch=use_branch,
            on_line=on_line,
            active_processes=active_processes,
            no_cache=no_cache,
        )
        last_result = result

        if not result.success or loop_idx >= max_loops:
            break

        # Run reviewer
        if on_event:
            await on_event({
                "type": "review_start",
                "agent": agent.name,
                "reviewer": reviewer.name,
                "loop": loop_idx + 1,
            })

        review_context = {agent.name: result.output}
        review_task = agent.review_criteria or (
            f"Review the output from '{agent.name}'. "
            "If the work is satisfactory, write APPROVE. "
            "If changes are needed, write REJECT and explain what needs to change."
        )

        review_result = await run_agent_streaming(
            agent=reviewer,
            task=review_task,
            work_dir=work_dir,
            context=review_context,
            permission_mode=permission_mode,
            on_line=lambda name, line: on_event({
                "type": "agent_output",
                "agent": f"{name} (review)",
                "line": line,
            }) if on_event else None,
            active_processes=active_processes,
            no_cache=True,
        )

        verdict = _parse_review_verdict(review_result.output)

        if on_event:
            await on_event({
                "type": "review_result",
                "agent": agent.name,
                "reviewer": reviewer.name,
                "verdict": verdict,
                "loop": loop_idx + 1,
            })

        if verdict == "PASS":
            break

        if on_event:
            await on_event({
                "type": "review_retry",
                "agent": agent.name,
                "loop": loop_idx + 2,
                "max_loops": max_loops,
            })

        review_feedback = (
            f"Your previous output was reviewed by '{reviewer.name}' and REJECTED.\n"
            f"Review feedback:\n{review_result.output}\n\n"
            "Please address the feedback and try again."
        )

    return last_result


# ─── Sandbox verification (async) ───

async def _verify_agent_output_async(
    agent: AgentDef,
    task: str,
    work_dir: str,
    context: Optional[Dict[str, str]],
    on_line: Optional[Callable[[str, str], Awaitable[None]]],
    on_event: Optional[Callable[[dict], Awaitable[None]]],
    permission_mode: str,
    use_branch: Optional[str],
    active_processes: Optional[List],
    no_cache: bool,
    initial_result: AgentResult,
) -> AgentResult:
    """Verify agent output async, retry if verification fails."""
    from ..sandbox import execute_code_async

    if not agent.verify_command:
        return initial_result

    last_result = initial_result
    for attempt in range(agent.max_verify_retries + 1):
        if on_event:
            await on_event({
                "type": "verify_start",
                "agent": agent.name,
                "command": agent.verify_command,
                "attempt": attempt + 1,
            })

        verify_result = await execute_code_async(agent.verify_command, work_dir)

        if on_event:
            await on_event({
                "type": "verify_result",
                "agent": agent.name,
                "exit_code": verify_result.exit_code,
                "duration": verify_result.duration,
                "attempt": attempt + 1,
            })

        if verify_result.exit_code == 0:
            return last_result

        if attempt >= agent.max_verify_retries:
            break

        if on_event:
            await on_event({
                "type": "verify_retry",
                "agent": agent.name,
                "attempt": attempt + 2,
                "max_retries": agent.max_verify_retries,
            })

        error_context = dict(context or {})
        error_context["_verification_error"] = (
            f"Your changes failed verification.\n"
            f"Command: {agent.verify_command}\n"
            f"Exit code: {verify_result.exit_code}\n"
            f"stdout: {verify_result.stdout}\n"
            f"stderr: {verify_result.stderr}\n\n"
            f"Fix the issues and try again."
        )

        last_result = await run_agent_streaming(
            agent=agent,
            task=task,
            work_dir=work_dir,
            context=error_context,
            permission_mode=permission_mode,
            use_branch=use_branch,
            on_line=on_line,
            active_processes=active_processes,
            no_cache=True,
        )

        if not last_result.success:
            break

    return last_result


# ─── Team execution ───

async def run_team_streaming(
    team: TeamDef,
    on_event: Callable[[dict], Awaitable[None]],
    permission_mode: str = "default",
    active_processes: Optional[List] = None,
    no_cache: bool = False,
) -> List[AgentResult]:
    """Run a full team with streaming events."""
    if active_processes is None:
        active_processes = []

    if team.strategy == "orchestrated" and team.orchestrator:
        return await run_team_orchestrated(team, on_event, permission_mode, active_processes)

    return await _run_team_pipeline(team, on_event, permission_mode, active_processes, no_cache)


async def _run_team_pipeline(
    team: TeamDef,
    on_event: Callable[[dict], Awaitable[None]],
    permission_mode: str = "default",
    active_processes: Optional[List] = None,
    no_cache: bool = False,
) -> List[AgentResult]:
    """Pipeline mode: wave-based execution."""
    from ..state import create_initial_state, extract_state_patch, apply_patch
    from ..scheduler import BudgetTracker, sort_wave_by_priority

    waves = team.execution_order()
    results: Dict[str, AgentResult] = {}
    all_results: List[AgentResult] = []

    work_dir = str(Path(team.work_dir).resolve())
    is_git = await _is_git_repo(work_dir)
    base_branch = await _git_run("git branch --show-current", work_dir) if is_git else None

    # Initialize shared state and budget
    shared_state = create_initial_state(team.shared_state) if team.shared_state is not None else None
    budget = BudgetTracker(budget_tokens=team.budget_tokens)

    # Send execution plan
    wave_plan = []
    for wave in waves:
        wave_plan.append([{"name": a.name, "mode": a.mode, "model": a.model} for a in wave])
    await on_event({"type": "run_plan", "waves": wave_plan})

    git_lock = asyncio.Lock()

    for wave_idx, wave in enumerate(waves):
        coders_in_wave = [a for a in wave if a.mode == "code"]
        need_branches = len(coders_in_wave) > 1 and is_git

        await on_event({
            "type": "wave_start",
            "wave_index": wave_idx,
            "total_waves": len(waves),
        })

        if need_branches:
            await on_event({
                "type": "info",
                "message": f"Wave {wave_idx+1}: {len(coders_in_wave)} code agents — using git branches",
            })

        async def run_one(agent):
            nonlocal shared_state

            context = {}
            for dep_name in (agent.depends_on or []):
                if dep_name in results and results[dep_name].success:
                    context[dep_name] = results[dep_name].output

            branch = None
            if need_branches and agent.mode == "code":
                branch = f"agent-lab/{team.name}/{agent.name}"
                async with git_lock:
                    await _git_run(f"git checkout {base_branch}", work_dir)

            await on_event({
                "type": "agent_start",
                "agent": agent.name,
                "wave": wave_idx + 1,
                "total_waves": len(waves),
            })

            on_line_cb = lambda name, line: on_event({
                "type": "agent_output",
                "agent": name,
                "line": line,
            })

            # Choose execution path: review loop or direct
            if agent.review_by and agent.max_review_loops > 0:
                reviewer = team.get_agent(agent.review_by)
                if reviewer:
                    result = await run_agent_with_review_streaming(
                        agent=agent, reviewer=reviewer, task=team.task,
                        work_dir=work_dir, context=context if context else None,
                        permission_mode=permission_mode, use_branch=branch,
                        on_line=on_line_cb, on_event=on_event,
                        active_processes=active_processes, no_cache=no_cache,
                    )
                else:
                    result = await run_agent_streaming(
                        agent=agent, task=team.task, work_dir=work_dir,
                        context=context if context else None,
                        permission_mode=permission_mode, use_branch=branch,
                        on_line=on_line_cb, active_processes=active_processes,
                        no_cache=no_cache, shared_state=shared_state,
                    )
            else:
                result = await run_agent_streaming(
                    agent=agent, task=team.task, work_dir=work_dir,
                    context=context if context else None,
                    permission_mode=permission_mode, use_branch=branch,
                    on_line=on_line_cb, active_processes=active_processes,
                    no_cache=no_cache, shared_state=shared_state,
                )

            # Sandbox verification (outermost layer)
            if result.success and agent.verify_command:
                result = await _verify_agent_output_async(
                    agent=agent,
                    task=team.task,
                    work_dir=work_dir,
                    context=context if context else None,
                    on_line=on_line_cb,
                    on_event=on_event,
                    permission_mode=permission_mode,
                    use_branch=branch,
                    active_processes=active_processes,
                    no_cache=no_cache,
                    initial_result=result,
                )

            await on_event({
                "type": "agent_done",
                "agent": result.agent_name,
                "exit_code": result.exit_code,
                "duration": result.duration,
                "output": result.output,
                "branch": result.branch,
                "retry_count": result.retry_count,
                "token_count": result.token_count,
            })

            return result

        wave = sort_wave_by_priority(wave)
        wave_results = await asyncio.gather(*[run_one(a) for a in wave])

        for r in wave_results:
            results[r.agent_name] = r
            all_results.append(r)
            # Extract and apply state patches
            if shared_state is not None and r.success:
                patch = extract_state_patch(r.output)
                if patch:
                    shared_state = apply_patch(shared_state, patch)
                    await on_event({
                        "type": "state_update",
                        "agent": r.agent_name,
                        "patch": patch,
                        "state": shared_state,
                    })
            # Track budget
            if r.token_count:
                agent_def = team.get_agent(r.agent_name)
                budget.record(r.token_count, agent_def.model if agent_def else "sonnet")

        await on_event({"type": "wave_done", "wave_index": wave_idx})

        # Merge branches if needed
        if need_branches and is_git:
            async with git_lock:
                await _git_run(f"git checkout {base_branch}", work_dir)
                for r in wave_results:
                    if r.branch and r.success:
                        if team.smart_merge:
                            from ..smart_merge import attempt_smart_merge_async
                            status = await attempt_smart_merge_async(r.branch, base_branch, work_dir)
                        else:
                            merge_proc = await asyncio.create_subprocess_exec(
                                "git", "merge", r.branch, "--no-edit",
                                stdout=asyncio.subprocess.PIPE,
                                stderr=asyncio.subprocess.PIPE,
                                cwd=work_dir,
                            )
                            stdout, stderr = await merge_proc.communicate()
                            if merge_proc.returncode != 0:
                                abort_proc = await asyncio.create_subprocess_exec(
                                    "git", "merge", "--abort",
                                    stdout=asyncio.subprocess.PIPE,
                                    stderr=asyncio.subprocess.PIPE,
                                    cwd=work_dir,
                                )
                                await abort_proc.communicate()
                                status = f"conflict: {stderr.decode()}"
                            else:
                                status = "merged"

                        merge_type = "merge_conflict" if "conflict" in status else "merge_resolved" if "smart" in status else "merge_info"
                        await on_event({
                            "type": merge_type,
                            "branch": r.branch,
                            "status": status,
                        })

        # Dynamic dependencies
        if team.allow_dynamic_deps:
            from ..directives import parse_directives

            dynamic_to_activate = []
            for r in wave_results:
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
                names = ", ".join(a.name for a in dynamic_to_activate)
                await on_event({
                    "type": "info",
                    "message": f"Dynamic activation: {names}",
                })

                dyn_wave_idx = wave_idx + 1
                await on_event({
                    "type": "wave_start",
                    "wave_index": dyn_wave_idx,
                    "total_waves": len(waves) + 1,
                })

                async def run_dynamic(dyn_agent):
                    dyn_context = {}
                    for dep_name in (dyn_agent.depends_on or []):
                        if dep_name in results and results[dep_name].success:
                            dyn_context[dep_name] = results[dep_name].output

                    await on_event({
                        "type": "agent_start",
                        "agent": dyn_agent.name,
                        "wave": dyn_wave_idx + 1,
                        "total_waves": len(waves) + 1,
                        "dynamic": True,
                    })

                    dyn_result = await run_agent_streaming(
                        agent=dyn_agent,
                        task=team.task,
                        work_dir=work_dir,
                        context=dyn_context if dyn_context else None,
                        permission_mode=permission_mode,
                        on_line=lambda name, line: on_event({
                            "type": "agent_output",
                            "agent": name,
                            "line": line,
                        }),
                        active_processes=active_processes,
                        no_cache=no_cache,
                    )

                    await on_event({
                        "type": "agent_done",
                        "agent": dyn_result.agent_name,
                        "exit_code": dyn_result.exit_code,
                        "duration": dyn_result.duration,
                        "output": dyn_result.output,
                        "branch": dyn_result.branch,
                        "retry_count": dyn_result.retry_count,
                        "token_count": dyn_result.token_count,
                    })

                    return dyn_result

                dyn_results = await asyncio.gather(*[run_dynamic(a) for a in dynamic_to_activate])
                for dr in dyn_results:
                    results[dr.agent_name] = dr
                    all_results.append(dr)

                await on_event({"type": "wave_done", "wave_index": dyn_wave_idx})

    await on_event({
        "type": "run_done",
        "results": [
            {
                "agent_name": r.agent_name,
                "exit_code": r.exit_code,
                "duration": r.duration,
                "branch": r.branch,
                "retry_count": r.retry_count,
                "token_count": r.token_count,
            }
            for r in all_results
        ],
    })

    return all_results


async def run_team_orchestrated(
    team: TeamDef,
    on_event: Callable[[dict], Awaitable[None]],
    permission_mode: str = "default",
    active_processes: Optional[List] = None,
) -> List[AgentResult]:
    """Orchestrated mode: one agent decides which workers to call and when."""
    work_dir = str(Path(team.work_dir).resolve())

    # Find orchestrator and workers
    orch_agent = None
    workers = []
    for agent in team.agents:
        if agent.name == team.orchestrator:
            orch_agent = agent
        else:
            workers.append(agent)

    if not orch_agent:
        await on_event({"type": "error", "message": f"Orchestrator '{team.orchestrator}' not found"})
        return []

    # Create temp worker configs so orchestrator can call them
    tmp_dir = tempfile.mkdtemp(prefix="agent-lab-workers-")
    worker_commands = []

    for w in workers:
        config_path = os.path.join(tmp_dir, f"{w.name}.json")
        config = {
            "name": w.name,
            "role": w.role,
            "task": w.task,
            "mode": w.mode,
            "model": w.model,
            "effort": w.effort,
            "allowed_tools": w.allowed_tools,
        }
        with open(config_path, "w") as f:
            json.dump(config, f)

        worker_commands.append({
            "name": w.name,
            "role": w.role,
            "mode": w.mode,
            "model": w.model,
            "command": f'agent-lab worker "{config_path}" "YOUR TASK HERE" --work-dir "{work_dir}" --permission-mode {permission_mode}',
        })

    # Build orchestrator system prompt
    worker_list = "\n".join([
        f'- **{w["name"]}** ({w["mode"]} mode, {w["model"]}): {w["role"]}\n'
        f'  Call with: `{w["command"]}`'
        for w in worker_commands
    ])

    orch_system = (
        f"You are the orchestrator '{orch_agent.name}'. {orch_agent.role}\n\n"
        f"# Team Goal\n{team.task}\n\n"
        f"# Available Workers\nYou have these worker agents. Call them via Bash when needed:\n\n"
        f"{worker_list}\n\n"
        f"# Instructions\n"
        f"1. Analyze the goal and decide which worker(s) to call and in what order.\n"
        f"2. Call workers by running their command via Bash. Replace YOUR TASK HERE with the specific task.\n"
        f"3. Read their output and decide the next step.\n"
        f"4. You can call workers multiple times, in any order, or skip workers that aren't needed.\n"
        f"5. You can also do work yourself (read/edit files) if appropriate.\n"
        f"6. When done, provide a final summary of what was accomplished.\n\n"
        f"Be strategic. Don't call all workers blindly — use your judgment."
    )

    # Create orchestrator AgentDef with custom system prompt and Bash access
    orch_def = AgentDef(
        name=orch_agent.name,
        role=orch_agent.role,
        mode=orch_agent.mode,
        model=orch_agent.model,
        effort=orch_agent.effort,
        allowed_tools=["Read", "Write", "Edit", "Glob", "Grep", "Bash"],
    )

    # Send plan event
    await on_event({
        "type": "run_plan",
        "waves": [[{"name": orch_agent.name, "mode": orch_agent.mode, "model": orch_agent.model}]],
    })

    await on_event({
        "type": "info",
        "message": f"Orchestrated mode: {orch_agent.name} will call workers as needed",
    })

    await on_event({
        "type": "wave_start",
        "wave_index": 0,
        "total_waves": 1,
    })

    await on_event({
        "type": "agent_start",
        "agent": orch_agent.name,
        "wave": 1,
        "total_waves": 1,
    })

    # Build the prompt
    prompt = build_prompt(team.task, orch_def)

    # Override system prompt with the orchestrator-specific one
    cmd = [
        "claude",
        "--print",
        "--system-prompt", orch_system,
        "--model", orch_def.model,
        "--effort", orch_def.effort,
        "--output-format", "text",
        "--permission-mode", permission_mode,
        "--allowed-tools", ",".join(orch_def.allowed_tools),
    ]

    start_time = time.time()
    output_lines = []

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=work_dir,
        )

        if active_processes is not None:
            active_processes.append(proc)

        proc.stdin.write(prompt.encode())
        await proc.stdin.drain()
        proc.stdin.close()

        async def read_stream(stream, prefix=""):
            while True:
                line = await stream.readline()
                if not line:
                    break
                decoded = line.decode().rstrip("\n")
                output_lines.append(prefix + decoded)
                await on_event({
                    "type": "agent_output",
                    "agent": orch_agent.name,
                    "line": prefix + decoded,
                })

        await asyncio.gather(
            read_stream(proc.stdout),
            read_stream(proc.stderr, "[stderr] "),
        )

        await proc.wait()
        exit_code = proc.returncode

        if active_processes is not None and proc in active_processes:
            active_processes.remove(proc)

    except Exception as e:
        output_lines.append(f"[ERROR] {e}")
        exit_code = 1

    end_time = time.time()
    duration = end_time - start_time
    output = "\n".join(output_lines)

    result = AgentResult(
        agent_name=orch_agent.name,
        output=output,
        exit_code=exit_code,
        duration=duration,
        start_time=start_time,
        end_time=end_time,
        retry_count=0,
        token_count=len(output) // 4,
    )

    await on_event({
        "type": "agent_done",
        "agent": result.agent_name,
        "exit_code": result.exit_code,
        "duration": result.duration,
        "output": result.output,
        "branch": None,
        "retry_count": result.retry_count,
        "token_count": result.token_count,
    })

    await on_event({"type": "wave_done", "wave_index": 0})

    await on_event({
        "type": "run_done",
        "results": [{
            "agent_name": result.agent_name,
            "exit_code": result.exit_code,
            "duration": result.duration,
            "branch": None,
            "retry_count": result.retry_count,
            "token_count": result.token_count,
        }],
    })

    # Cleanup temp files
    import shutil
    shutil.rmtree(tmp_dir, ignore_errors=True)

    return [result]
