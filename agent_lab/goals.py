"""Goal-driven execution: define success/stop conditions.

Goals tell the runtime WHEN to stop. Instead of running all agents
once, the runtime loops until goals are met or stop conditions trigger.

YAML example:
  goals:
    - type: state_equals
      key: tests_passed
      value: true
    - type: command_succeeds
      command: "pytest tests/ -x"
    - type: state_empty
      key: issues
  stop:
    max_iterations: 10
    max_duration: 600
"""

import subprocess
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class GoalDef:
    """A single goal condition."""
    type: str  # "state_equals", "state_not_empty", "state_empty", "command_succeeds", "all_agents_passed"
    key: Optional[str] = None
    value: Any = None
    command: Optional[str] = None
    message: str = ""


@dataclass
class StopCondition:
    """When to stop even if goals aren't met."""
    max_iterations: int = 10
    max_duration: int = 600  # seconds
    max_consecutive_failures: int = 3


@dataclass
class GoalResult:
    """Result of evaluating all goals."""
    all_met: bool
    results: List[Dict[str, Any]]  # per-goal results
    reason: str = ""


def load_goals(data: List[Dict]) -> List[GoalDef]:
    """Load goal definitions from YAML."""
    goals = []
    for g in data:
        if isinstance(g, str):
            goals.append(GoalDef(type=g))
        elif isinstance(g, dict):
            goals.append(GoalDef(
                type=g.get("type", "state_equals"),
                key=g.get("key"),
                value=g.get("value"),
                command=g.get("command"),
                message=g.get("message", ""),
            ))
    return goals


def load_stop_condition(data: Dict) -> StopCondition:
    """Load stop condition from YAML."""
    return StopCondition(
        max_iterations=data.get("max_iterations", 10),
        max_duration=data.get("max_duration", 600),
        max_consecutive_failures=data.get("max_consecutive_failures", 3),
    )


def evaluate_goals(
    goals: List[GoalDef],
    state: Dict[str, Any],
    work_dir: str = ".",
) -> GoalResult:
    """Evaluate all goals against current state."""
    if not goals:
        return GoalResult(all_met=True, results=[], reason="no goals defined")

    results = []
    all_met = True

    for goal in goals:
        met, reason = _evaluate_single(goal, state, work_dir)
        results.append({
            "type": goal.type,
            "key": goal.key,
            "met": met,
            "reason": reason,
        })
        if not met:
            all_met = False

    reason = "all goals met" if all_met else "; ".join(
        r["reason"] for r in results if not r["met"]
    )

    return GoalResult(all_met=all_met, results=results, reason=reason)


def check_stop(
    stop: StopCondition,
    iteration: int,
    start_time: float,
    consecutive_failures: int,
) -> Optional[str]:
    """Check if a stop condition is triggered. Returns reason or None."""
    if iteration >= stop.max_iterations:
        return f"max iterations reached ({stop.max_iterations})"
    elapsed = time.time() - start_time
    if elapsed >= stop.max_duration:
        return f"max duration reached ({stop.max_duration}s)"
    if consecutive_failures >= stop.max_consecutive_failures:
        return f"too many consecutive failures ({stop.max_consecutive_failures})"
    return None


def format_goals_status(result: GoalResult) -> str:
    """Format goal evaluation for display/prompt."""
    lines = []
    for r in result.results:
        icon = "+" if r["met"] else "-"
        lines.append(f"  [{icon}] {r['type']}"
                      + (f" ({r['key']})" if r.get("key") else "")
                      + f": {r['reason']}")
    return "\n".join(lines)


# ─── Goal evaluators ───

def _evaluate_single(goal: GoalDef, state: Dict, work_dir: str) -> tuple:
    fn = _EVALUATORS.get(goal.type)
    if fn is None:
        return False, f"unknown goal type: {goal.type}"
    return fn(goal, state, work_dir)


def _eval_state_equals(goal: GoalDef, state: Dict, _wd: str) -> tuple:
    if not goal.key:
        return False, "no key specified"
    actual = _deep_get(state, goal.key)
    if actual == goal.value:
        return True, f"{goal.key} == {goal.value}"
    return False, f"{goal.key} is {actual}, expected {goal.value}"


def _eval_state_not_empty(goal: GoalDef, state: Dict, _wd: str) -> tuple:
    if not goal.key:
        return False, "no key specified"
    actual = _deep_get(state, goal.key)
    if actual:
        return True, f"{goal.key} is not empty"
    return False, f"{goal.key} is empty"


def _eval_state_empty(goal: GoalDef, state: Dict, _wd: str) -> tuple:
    if not goal.key:
        return False, "no key specified"
    actual = _deep_get(state, goal.key)
    if not actual:
        return True, f"{goal.key} is empty"
    return False, f"{goal.key} has {len(actual) if hasattr(actual, '__len__') else 1} items"


def _eval_command_succeeds(goal: GoalDef, _state: Dict, work_dir: str) -> tuple:
    if not goal.command:
        return False, "no command specified"
    try:
        result = subprocess.run(
            goal.command, shell=True, capture_output=True, text=True,
            cwd=work_dir, timeout=60,
        )
        if result.returncode == 0:
            return True, f"command succeeded: {goal.command}"
        return False, f"command failed (exit {result.returncode}): {result.stderr[:100]}"
    except Exception as e:
        return False, f"command error: {e}"


def _eval_all_agents_passed(goal: GoalDef, state: Dict, _wd: str) -> tuple:
    agent_results = state.get("_agent_results", {})
    if not agent_results:
        return False, "no agents have run yet"
    failed = [n for n, r in agent_results.items() if not r.get("success", False)]
    if failed:
        return False, f"agents failed: {', '.join(failed)}"
    return True, "all agents passed"


def _deep_get(d: Dict, key: str) -> Any:
    """Get a value from a dict using dot notation (a.b.c)."""
    parts = key.split(".")
    current = d
    for part in parts:
        if isinstance(current, dict):
            current = current.get(part)
        else:
            return None
    return current


_EVALUATORS = {
    "state_equals": _eval_state_equals,
    "state_not_empty": _eval_state_not_empty,
    "state_empty": _eval_state_empty,
    "command_succeeds": _eval_command_succeeds,
    "all_agents_passed": _eval_all_agents_passed,
}
