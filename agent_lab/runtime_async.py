"""Async adaptive runtime: same logic as runtime.py but with streaming.

Uses run_agent_streaming() for line-by-line output via WebSocket.
Does NOT replace runtime.py — CLI continues to use the sync version.
This is used only by the web UI for live project execution.
"""

import json
import time
from copy import deepcopy
from pathlib import Path
from typing import Awaitable, Callable, Dict, List, Optional

from .models import AgentDef, TeamDef
from .runner import AgentResult, build_prompt
from .web.async_runner import run_agent_streaming
from .state import create_initial_state, extract_state_patch, apply_patch
from .goals import (
    load_goals, load_stop_condition, StopCondition,
    evaluate_goals, check_stop, format_goals_status,
)
from .protocol import (
    extract_decision, extract_summary, build_runtime_prompt,
)
from .invariants import (
    validate_state, validate_state_patch, validate_controller_output,
    validate_evaluator_output, validate_worker_output,
    recover_controller_decision, recover_evaluator_summary,
    detect_stale_loop, compute_agent_penalties,
)
from .scheduler import BudgetTracker


async def run_team_adaptive_streaming(
    team: TeamDef,
    on_event: Callable[[dict], Awaitable[None]],
    permission_mode: str = "default",
    active_processes: Optional[List] = None,
    no_cache: bool = False,
) -> List[AgentResult]:
    """Async adaptive runtime with streaming output.

    Same logic as run_team_adaptive() but uses async agent execution
    and emits structured events for real-time UI updates.
    """
    if active_processes is None:
        active_processes = []

    work_dir = str(Path(team.work_dir).resolve())

    # ─── Initialize ───
    default_state = {
        "plan": {}, "files_modified": [], "tests_passed": None,
        "issues": [], "decisions": [], "iteration": 0, "_agent_results": {},
    }
    state = create_initial_state(team.shared_state or default_state)

    ok, reason = validate_state(state)
    if not ok:
        await on_event({"type": "error", "message": f"Invalid initial state: {reason}"})
        return []

    goals = load_goals(team.goals) if team.goals else []
    stop = load_stop_condition(team.stop) if team.stop else StopCondition()
    budget = BudgetTracker(budget_tokens=team.budget_tokens)

    # System agents
    controller = _find_system_agent(team, "controller")
    evaluator = _find_system_agent(team, "evaluator")
    planner = _find_system_agent(team, "planner")
    workers = {a.name: a for a in team.agents if a.name not in
               [x.name for x in [controller, evaluator, planner] if x]}

    all_results: List[AgentResult] = []
    recent_outputs: Dict[str, str] = {}
    state_history: List[Dict] = [deepcopy(state)]
    execution_history: List[Dict] = []
    start_time = time.time()
    consecutive_failures = 0
    stop_reason = ""

    await on_event({
        "type": "info",
        "message": f"Adaptive runtime | Goals: {len(goals)} | Workers: {len(workers)}",
    })

    # ─── Main loop ───
    for iteration in range(stop.max_iterations):
        state = apply_patch(state, {"iteration": iteration + 1})

        await on_event({
            "type": "iteration_start",
            "iteration": iteration + 1,
            "max_iterations": stop.max_iterations,
        })

        # 1. Stop conditions
        stop_reason = check_stop(stop, iteration, start_time, consecutive_failures) or ""
        if stop_reason:
            await on_event({"type": "info", "message": f"Stop: {stop_reason}"})
            break

        if budget.over_budget:
            stop_reason = "budget exhausted"
            await on_event({"type": "info", "message": f"Stop: {stop_reason}"})
            break

        # 2. Convergence
        if detect_stale_loop(state_history, window=3):
            stop_reason = "state converged (no changes in 3 iterations)"
            await on_event({"type": "info", "message": f"Stop: {stop_reason}"})
            break

        # 3. Planner
        if planner and (iteration == 0 or consecutive_failures > 0):
            planner_result = await _run_system_agent_async(
                planner, "planner", team.task, state, iteration + 1,
                goals, work_dir, permission_mode, on_event, active_processes,
            )
            all_results.append(planner_result)
            state = _apply_result_to_state(state, planner_result)
            recent_outputs[planner.name] = _get_summary(planner_result)

        # 4. Penalties
        penalties = compute_agent_penalties(execution_history)

        # 5. Controller decision
        worker_names_executed = {e["agent_name"] for e in execution_history}
        any_worker_ran = bool(worker_names_executed & set(workers.keys()))

        agents_to_run = await _decide_next_agents_async(
            controller, team, state, iteration + 1, goals,
            workers, work_dir, permission_mode, on_event, active_processes,
            all_results, recent_outputs, penalties,
        )

        # Bootstrap fallback
        if not agents_to_run and not any_worker_ran:
            fallback = [(n, None) for n in workers if penalties.get(n, 0) <= 2.0]
            if fallback:
                agents_to_run = fallback[:2]
                names = ", ".join(n for n, _ in agents_to_run)
                await on_event({"type": "info", "message": f"Bootstrap: forcing [{names}]"})

        # Goal fallback
        if not agents_to_run and goals:
            goal_result = evaluate_goals(goals, state, work_dir)
            if not goal_result.all_met:
                fallback = [(n, None) for n in workers if penalties.get(n, 0) <= 2.0]
                if fallback:
                    agents_to_run = fallback[:1]
                    await on_event({"type": "info", "message": f"Fallback: forcing [{agents_to_run[0][0]}]"})

        if not agents_to_run:
            stop_reason = "controller: no more agents"
            await on_event({"type": "info", "message": f"Stop: {stop_reason}"})
            break

        # 6. Execute agents
        wave_failed = False
        for agent_name, task_override in agents_to_run:
            agent = workers.get(agent_name) or team.get_agent(agent_name)
            if not agent:
                continue

            penalty = penalties.get(agent_name, 0)
            if penalty > 2.0:
                await on_event({"type": "info", "message": f"Skipping {agent_name} (penalty={penalty:.1f})"})
                continue

            # Emit agent_start
            agent_type = "worker"
            await on_event({
                "type": "agent_start",
                "agent": agent.name,
                "role": agent.role,
                "agent_type": agent_type,
                "mode": agent.mode,
                "model": agent.model,
                "iteration": iteration + 1,
            })

            effective_task = task_override or team.task
            context = {}
            for dep_name in (agent.depends_on or []):
                if dep_name in recent_outputs:
                    context[dep_name] = recent_outputs[dep_name]

            # Run agent with streaming
            result = await run_agent_streaming(
                agent=agent,
                task=build_prompt(effective_task, agent, context if context else None, shared_state=state),
                work_dir=work_dir,
                permission_mode=permission_mode,
                on_line=_make_output_cb(on_event),
                active_processes=active_processes,
                no_cache=no_cache,
            )
            all_results.append(result)

            # Validate
            ok, reason = validate_worker_output(result.output, agent.name)
            if not ok:
                await on_event({"type": "info", "message": f"Warning: {reason}"})

            # Emit agent_done
            await on_event({
                "type": "agent_done",
                "agent": result.agent_name,
                "success": result.success,
                "exit_code": result.exit_code,
                "duration": result.duration,
                "token_count": result.token_count,
            })

            execution_history.append({
                "agent_name": agent.name,
                "success": result.success,
                "iteration": iteration + 1,
            })

            # State patches
            state = _apply_result_to_state(state, result)
            recent_outputs[agent.name] = _get_summary(result)

            # Emit state update
            await on_event({
                "type": "state_update",
                "agent": agent.name,
                "state": state,
            })

            # Budget
            if result.token_count:
                budget.record(result.token_count, agent.model)

            if not result.success:
                wave_failed = True

        # 7. Failures
        if wave_failed:
            consecutive_failures += 1
        else:
            consecutive_failures = 0

        # 8. State invariant
        ok, reason = validate_state(state)
        if not ok:
            await on_event({"type": "info", "message": f"State invariant violation: {reason}"})

        # 9. State history
        state_history.append(deepcopy(state))

        # 10. Evaluator
        if evaluator:
            eval_result = await _run_system_agent_async(
                evaluator, "evaluator", team.task, state, iteration + 1,
                goals, work_dir, permission_mode, on_event, active_processes,
            )
            all_results.append(eval_result)
            state = _apply_result_to_state(state, eval_result)

            ok, reason, summary = validate_evaluator_output(eval_result.output)
            if not ok:
                summary = recover_evaluator_summary(eval_result.output)

            if summary and not summary.get("should_continue", True):
                stop_reason = f"evaluator: {summary.get('reason', 'decided to stop')}"
                await on_event({"type": "info", "message": f"Stop: {stop_reason}"})
                break

        # 11. Goals
        if goals:
            goal_result = evaluate_goals(goals, state, work_dir)
            status = "ALL MET" if goal_result.all_met else "in progress"
            await on_event({
                "type": "goals_update",
                "all_met": goal_result.all_met,
                "status": status,
                "details": goal_result.results,
            })

            if goal_result.all_met:
                stop_reason = "all goals met"
                await on_event({"type": "info", "message": f"Stop: {stop_reason}"})
                break
    else:
        stop_reason = stop_reason or f"completed {stop.max_iterations} iterations"

    # ─── Finalize ───
    await on_event({
        "type": "run_done",
        "stop_reason": stop_reason,
        "iterations": min(iteration + 1, stop.max_iterations),
        "duration": time.time() - start_time,
        "agents_run": len(all_results),
        "results": [
            {"agent_name": r.agent_name, "success": r.success, "duration": r.duration}
            for r in all_results
        ],
    })

    return all_results


# ─── Helpers ───


def _make_output_cb(on_event):
    """Create an async on_line callback for agent streaming."""
    async def _on_line(name, line):
        await on_event({
            "type": "agent_output",
            "agent": name,
            "line": line,
        })
    return _on_line


def _find_system_agent(team: TeamDef, role: str) -> Optional[AgentDef]:
    if team.system_agents:
        name = team.system_agents.get(role)
        if name:
            return team.get_agent(name)
    for agent in team.agents:
        if agent.name == role:
            return agent
    return None


async def _run_system_agent_async(
    agent, role_type, task, state, iteration, goals,
    work_dir, permission_mode, on_event, active_processes,
) -> AgentResult:
    """Run a system agent (controller/evaluator/planner) with streaming."""
    goal_status = None
    if goals:
        goal_result = evaluate_goals(goals, state, work_dir)
        goal_status = format_goals_status(goal_result)

    prompt = build_runtime_prompt(task, agent.name, state, iteration, goal_status)

    await on_event({
        "type": "agent_start",
        "agent": agent.name,
        "role": agent.role,
        "agent_type": role_type,
        "mode": agent.mode,
        "model": agent.model,
        "iteration": iteration,
    })

    result = await run_agent_streaming(
        agent=agent,
        task=build_prompt(task, agent, {"_runtime_prompt": prompt}, shared_state=state),
        work_dir=work_dir,
        permission_mode=permission_mode,
        on_line=_make_output_cb(on_event),
        active_processes=active_processes,
        no_cache=True,
    )

    await on_event({
        "type": "agent_done",
        "agent": result.agent_name,
        "success": result.success,
        "exit_code": result.exit_code,
        "duration": result.duration,
        "token_count": result.token_count,
        "agent_type": role_type,
    })

    return result


async def _decide_next_agents_async(
    controller, team, state, iteration, goals,
    workers, work_dir, permission_mode, on_event, active_processes,
    all_results, recent_outputs, penalties,
) -> List[tuple]:
    """Decide next agents with streaming controller execution."""
    if controller:
        result = await _run_system_agent_async(
            controller, "controller", team.task, state, iteration,
            goals, work_dir, permission_mode, on_event, active_processes,
        )
        all_results.append(result)

        ok, reason, decision = validate_controller_output(result.output)
        if not ok:
            decision = recover_controller_decision(result.output, list(workers.keys()))

        if decision:
            next_agents = decision.get("next_agents", [])
            task_overrides = decision.get("task_override", {})
            ctrl_reason = decision.get("reason", "")

            filtered = [n for n in next_agents if penalties.get(n, 0) <= 2.0]

            if ctrl_reason:
                await on_event({"type": "info", "message": f"Controller: {ctrl_reason}"})

            return [(name, task_overrides.get(name)) for name in filtered]

        return []
    else:
        already_run = {r.agent_name for r in all_results}
        available = []
        for name, agent in workers.items():
            if name in already_run or penalties.get(name, 0) > 2.0:
                continue
            deps = set(agent.depends_on or [])
            if deps.issubset(already_run) or not deps:
                available.append((name, None))
        return available


def _apply_result_to_state(state, result):
    """Apply agent result to state (sync — no async needed)."""
    patch = extract_state_patch(result.output)
    if patch:
        ok, reason = validate_state_patch(patch)
        if ok:
            state = apply_patch(state, patch)

    agent_results = state.get("_agent_results", {})
    agent_results[result.agent_name] = {
        "success": result.success,
        "duration": result.duration,
        "exit_code": result.exit_code,
    }
    state = apply_patch(state, {"_agent_results": agent_results})

    summary = extract_summary(result.output)
    if summary:
        state = apply_patch(state, {f"_summary_{result.agent_name}": summary})

    return state


def _get_summary(result):
    summary = extract_summary(result.output)
    if summary:
        return json.dumps(summary, ensure_ascii=False)
    lines = result.output.strip().split("\n")
    if len(lines) <= 5:
        return result.output.strip()[:500]
    return "\n".join(lines[:5]) + f"\n... ({len(lines) - 5} more lines)"
