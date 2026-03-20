"""Adaptive runtime: the core execution loop.

Loop: execute → evaluate state → decide next step → repeat

Reliability features:
  - Invariants: state/output always valid, hard fail if broken
  - Recovery: fix broken output before failing
  - Penalties: don't re-run failed agents blindly
  - Convergence detection: stop if state stops changing
  - Metrics: track everything that matters
"""

import json
import time
from copy import deepcopy
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .models import AgentDef, TeamDef
from .runner import (
    AgentResult, run_agent, build_prompt, _is_git_repo,
    _get_current_branch, _git_run,
)
from .state import create_initial_state, extract_state_patch, apply_patch
from .goals import (
    GoalDef, StopCondition, load_goals, load_stop_condition,
    evaluate_goals, check_stop, format_goals_status,
)
from .awareness import analyze_changes, update_state_with_changes
from .protocol import (
    extract_decision, extract_summary, build_system_prompt,
    build_runtime_prompt,
)
from .invariants import (
    validate_state, validate_state_patch, validate_controller_output,
    validate_evaluator_output, validate_worker_output,
    recover_controller_decision, recover_evaluator_summary,
    detect_stale_loop, compute_agent_penalties,
)
from .scheduler import BudgetTracker
from .trace import ExecutionTrace
from .metrics import MetricsCollector


def run_team_adaptive(
    team: TeamDef,
    on_agent_start: Optional[Callable[[str, int, int], None]] = None,
    on_agent_done: Optional[Callable[[AgentResult], None]] = None,
    on_info: Optional[Callable[[str], None]] = None,
    permission_mode: str = "default",
    no_cache: bool = False,
) -> List[AgentResult]:
    """Run a team with the adaptive runtime loop."""
    work_dir = str(Path(team.work_dir).resolve())

    # ─── Initialize ───
    default_state = {
        "plan": {},
        "files_modified": [],
        "tests_passed": None,
        "issues": [],
        "decisions": [],
        "iteration": 0,
        "_agent_results": {},
    }
    state = create_initial_state(team.shared_state or default_state)

    # Validate initial state invariant
    ok, reason = validate_state(state)
    if not ok:
        raise ValueError(f"Invalid initial state: {reason}")

    goals = load_goals(team.goals) if team.goals else []
    stop = load_stop_condition(team.stop) if team.stop else StopCondition()
    budget = BudgetTracker(budget_tokens=team.budget_tokens)
    trace = ExecutionTrace(team.name, work_dir)
    mc = MetricsCollector(team.name, "adaptive", trace.run_id)

    is_git = _is_git_repo(work_dir)
    git_ref_before = _git_run("git rev-parse HEAD", work_dir) if is_git else None

    # System agents
    controller = _find_system_agent(team, "controller")
    evaluator = _find_system_agent(team, "evaluator")
    planner = _find_system_agent(team, "planner")
    workers = {a.name: a for a in team.agents if a.name not in
               [a.name for a in [controller, evaluator, planner] if a]}

    all_results: List[AgentResult] = []
    recent_outputs: Dict[str, str] = {}
    state_history: List[Dict] = [deepcopy(state)]
    execution_history: List[Dict] = []
    start_time = time.time()
    consecutive_failures = 0
    stop_reason = ""

    if on_info:
        on_info(f"Adaptive runtime | Goals: {len(goals)} | Workers: {len(workers)}")

    # ─── Main loop ───
    for iteration in range(stop.max_iterations):
        state = apply_patch(state, {"iteration": iteration + 1})
        trace.record("iteration_start", iteration=iteration + 1)
        mc.record_iteration()

        # 1. Stop conditions
        stop_reason = check_stop(stop, iteration, start_time, consecutive_failures) or ""
        if stop_reason:
            if on_info:
                on_info(f"Stop: {stop_reason}")
            trace.record("stop", reason=stop_reason)
            break

        if budget.over_budget:
            stop_reason = "budget exhausted"
            if on_info:
                on_info(f"Stop: {stop_reason}")
            trace.record("stop", reason=stop_reason)
            break

        # 2. Convergence detection
        if detect_stale_loop(state_history, window=3):
            stop_reason = "state converged (no changes in 3 iterations)"
            if on_info:
                on_info(f"Stop: {stop_reason}")
            trace.record("stop", reason=stop_reason)
            break

        # 3. Planner (first iteration or after failures)
        if planner and (iteration == 0 or consecutive_failures > 0):
            planner_result = _run_system_agent(
                planner, "planner", team.task, state, iteration + 1,
                goals, work_dir, permission_mode, trace, on_agent_start, on_agent_done,
            )
            all_results.append(planner_result)
            mc.record_agent_run(
                planner.name, planner.model, planner_result.success,
                planner_result.duration, planner_result.token_count or 0,
            )
            state = _apply_result_to_state(state, planner_result, trace)
            recent_outputs[planner.name] = _get_summary(planner_result)

        # 4. Compute penalties
        penalties = compute_agent_penalties(execution_history)

        # 5. Controller decision
        worker_names_executed = {e["agent_name"] for e in execution_history}
        any_worker_ran = bool(worker_names_executed & set(workers.keys()))

        agents_to_run = _decide_next_agents_safe(
            controller, team, state, iteration + 1, goals,
            workers, work_dir, permission_mode, trace,
            on_agent_start, on_agent_done, on_info,
            all_results, recent_outputs, penalties, mc,
        )

        # BOOTSTRAP: first iteration MUST run at least one worker
        if not agents_to_run and not any_worker_ran:
            # Force: pick first available worker
            fallback_workers = [
                (n, None) for n, a in workers.items()
                if penalties.get(n, 0) <= 2.0
            ]
            if fallback_workers:
                agents_to_run = fallback_workers[:2]  # Run up to 2
                if on_info:
                    names = ", ".join(n for n, _ in agents_to_run)
                    on_info(f"Bootstrap: forcing workers [{names}] (no worker has run yet)")
                trace.record("bootstrap", agents=[n for n, _ in agents_to_run])

        # FALLBACK: if controller says empty but goals NOT met, force a worker
        if not agents_to_run and goals:
            goal_result = evaluate_goals(goals, state, work_dir)
            if not goal_result.all_met:
                fallback_workers = [
                    (n, None) for n, a in workers.items()
                    if penalties.get(n, 0) <= 2.0
                ]
                if fallback_workers:
                    agents_to_run = fallback_workers[:1]
                    if on_info:
                        on_info(f"Fallback: goals not met, forcing worker [{agents_to_run[0][0]}]")
                    trace.record("fallback", agents=[n for n, _ in agents_to_run],
                                reason="goals not met but controller returned empty")

        if not agents_to_run:
            stop_reason = "controller: no more agents (goals verified as met or no workers available)"
            if on_info:
                on_info(f"Stop: {stop_reason}")
            trace.record("stop", reason=stop_reason)
            break

        # 6. Execute agents
        wave_failed = False
        for agent_name, task_override in agents_to_run:
            agent = workers.get(agent_name) or team.get_agent(agent_name)
            if not agent:
                continue

            # Penalty check: skip if penalty too high
            penalty = penalties.get(agent_name, 0)
            if penalty > 2.0:
                if on_info:
                    on_info(f"Skipping {agent_name} (penalty={penalty:.1f}, ran too many times)")
                trace.record("skipped", agent=agent_name, penalty=penalty)
                continue

            if on_agent_start:
                on_agent_start(agent.name, iteration + 1, stop.max_iterations)

            effective_task = task_override or team.task
            context = {}
            for dep_name in (agent.depends_on or []):
                if dep_name in recent_outputs:
                    context[dep_name] = recent_outputs[dep_name]

            result = run_agent(
                agent=agent, task=effective_task, work_dir=work_dir,
                context=context if context else None,
                permission_mode=permission_mode, no_cache=no_cache,
                shared_state=state, trace=trace,
            )
            all_results.append(result)

            # Validate worker output (invariant)
            ok, reason = validate_worker_output(result.output, agent.name)
            if not ok:
                trace.record("invariant_violation", agent=agent.name, reason=reason)
                if on_info:
                    on_info(f"Warning: {reason}")

            if on_agent_done:
                on_agent_done(result)

            # Track
            mc.record_agent_run(
                agent.name, agent.model, result.success,
                result.duration, result.token_count or 0, result.retry_count,
            )
            execution_history.append({
                "agent_name": agent.name, "success": result.success,
                "iteration": iteration + 1,
            })

            # State patches
            state = _apply_result_to_state(state, result, trace)
            recent_outputs[agent.name] = _get_summary(result)

            # Budget
            if result.token_count:
                budget.record(result.token_count, agent.model)

            # Code awareness
            if agent.mode == "code" and result.success and is_git:
                analysis = analyze_changes(work_dir, git_ref_before or "HEAD~1")
                if analysis.files_modified or analysis.files_created:
                    state = update_state_with_changes(state, agent.name, analysis)
                    trace.record("awareness", agent=agent.name, **analysis.to_dict())

            if not result.success:
                wave_failed = True

        # 7. Failures
        if wave_failed:
            consecutive_failures += 1
        else:
            consecutive_failures = 0

        # 8. State invariant check
        ok, reason = validate_state(state)
        if not ok:
            trace.record("invariant_violation", reason=f"state: {reason}")
            if on_info:
                on_info(f"State invariant violation: {reason}")

        # 9. State history (for convergence detection)
        state_history.append(deepcopy(state))

        # 10. Evaluator
        if evaluator:
            eval_result = _run_system_agent(
                evaluator, "evaluator", team.task, state, iteration + 1,
                goals, work_dir, permission_mode, trace,
                on_agent_start, on_agent_done,
            )
            all_results.append(eval_result)
            mc.record_agent_run(
                evaluator.name, evaluator.model, eval_result.success,
                eval_result.duration, eval_result.token_count or 0,
            )
            state = _apply_result_to_state(state, eval_result, trace)

            # Validate evaluator output (with recovery)
            ok, reason, summary = validate_evaluator_output(eval_result.output)
            if not ok:
                trace.record("invariant_recovery", agent=evaluator.name, reason=reason)
                summary = recover_evaluator_summary(eval_result.output)
                if on_info:
                    on_info(f"Evaluator output recovered: {reason}")

            if summary and not summary.get("should_continue", True):
                stop_reason = f"evaluator: {summary.get('reason', 'decided to stop')}"
                if on_info:
                    on_info(f"Stop: {stop_reason}")
                trace.record("stop", reason=stop_reason)
                break

        # 11. Goals
        goals_met = False
        if goals:
            goal_result = evaluate_goals(goals, state, work_dir)
            trace.record("goals", all_met=goal_result.all_met, details=goal_result.results)

            if on_info:
                status = "ALL MET" if goal_result.all_met else "in progress"
                on_info(f"Goals: {status}")

            if goal_result.all_met:
                goals_met = True
                stop_reason = "all goals met"
                if on_info:
                    on_info(f"Stop: {stop_reason}")
                trace.record("stop", reason=stop_reason)
                break
    else:
        stop_reason = stop_reason or f"completed {stop.max_iterations} iterations"

    # ─── Finalize ───
    goals_met = bool(goals and evaluate_goals(goals, state, work_dir).all_met)
    mc.record_finish(goals_met, stop_reason)
    metrics_path = mc.save(work_dir)

    trace.record_budget(budget.summary())
    trace.record("final_state", state=state)
    trace.record("metrics", **mc.metrics.to_dict())
    trace.finalize()

    if on_info:
        on_info(f"\n{mc.summary_text()}")
        on_info(f"Trace: {trace.path}")
        on_info(f"Metrics: {metrics_path}")

    return all_results


# ─── Helpers ───

def _find_system_agent(team: TeamDef, role: str) -> Optional[AgentDef]:
    if team.system_agents:
        name = team.system_agents.get(role)
        if name:
            return team.get_agent(name)
    for agent in team.agents:
        if agent.name == role:
            return agent
    return None


def _run_system_agent(
    agent, role_type, task, state, iteration, goals,
    work_dir, permission_mode, trace, on_start, on_done,
) -> AgentResult:
    goal_status = None
    if goals:
        goal_result = evaluate_goals(goals, state, work_dir)
        goal_status = format_goals_status(goal_result)

    prompt = build_runtime_prompt(task, agent.name, state, iteration, goal_status)

    if on_start:
        on_start(agent.name, iteration, iteration)

    result = run_agent(
        agent=agent, task=task, work_dir=work_dir,
        context={"_runtime_prompt": prompt},
        permission_mode=permission_mode, no_cache=True,
        shared_state=state, trace=trace,
    )

    if on_done:
        on_done(result)

    return result


def _decide_next_agents_safe(
    controller, team, state, iteration, goals,
    workers, work_dir, permission_mode, trace,
    on_start, on_done, on_info,
    all_results, recent_outputs, penalties, mc,
) -> List[tuple]:
    """Decide next agents with invariant validation and recovery."""

    if controller:
        result = _run_system_agent(
            controller, "controller", team.task, state, iteration,
            goals, work_dir, permission_mode, trace,
            on_start, on_done,
        )
        all_results.append(result)
        mc.record_agent_run(
            controller.name, controller.model, result.success,
            result.duration, result.token_count or 0,
        )

        # Validate controller output (invariant)
        ok, reason, decision = validate_controller_output(result.output)

        if not ok:
            # Recovery: try to extract decision from free text
            trace.record("invariant_recovery", agent=controller.name, reason=reason)
            if on_info:
                on_info(f"Controller recovery: {reason}")
            decision = recover_controller_decision(result.output, list(workers.keys()))

        if decision:
            next_agents = decision.get("next_agents", [])
            task_overrides = decision.get("task_override", {})
            reason = decision.get("reason", "")

            # Filter out heavily penalized agents
            filtered = []
            for name in next_agents:
                p = penalties.get(name, 0)
                if p > 2.0:
                    if on_info:
                        on_info(f"Controller wants {name} but penalty={p:.1f}, suggesting alternative")
                else:
                    filtered.append(name)

            if on_info and reason:
                on_info(f"Controller: {reason}")

            trace.record("decision", agent=controller.name,
                        next_agents=filtered, reason=reason)

            return [(name, task_overrides.get(name)) for name in filtered]

        return []

    else:
        # No controller: run unfinished workers respecting deps
        already_run = {r.agent_name for r in all_results}
        available = []
        for name, agent in workers.items():
            if name in already_run:
                continue
            if penalties.get(name, 0) > 2.0:
                continue
            deps = set(agent.depends_on or [])
            if deps.issubset(already_run) or not deps:
                available.append((name, None))
        return available


def _apply_result_to_state(state, result, trace):
    patch = extract_state_patch(result.output)
    if patch:
        ok, reason = validate_state_patch(patch)
        if ok:
            state = apply_patch(state, patch)
            trace.record_state_patch(result.agent_name, patch, state)
        else:
            trace.record("invariant_violation", agent=result.agent_name,
                        reason=f"bad state patch: {reason}")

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
