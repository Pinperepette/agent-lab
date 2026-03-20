"""System invariants and hard failure rules.

Invariants are conditions that MUST always hold. If broken,
the runtime stops with a clear error — it's a system bug, not an agent bug.

Hard failure rules catch and correct common problems before they cascade.
"""

import json
from typing import Any, Dict, List, Optional, Tuple

from .protocol import extract_blocks


class InvariantViolation(Exception):
    """Raised when a system invariant is broken."""
    pass


# ─── State invariants ───

def validate_state(state: Dict[str, Any]) -> Tuple[bool, str]:
    """Validate that state is well-formed. Returns (ok, reason)."""
    if not isinstance(state, dict):
        return False, f"state must be dict, got {type(state).__name__}"
    # State must be JSON-serializable
    try:
        json.dumps(state)
    except (TypeError, ValueError) as e:
        return False, f"state is not JSON-serializable: {e}"
    return True, "ok"


def validate_state_patch(patch: Dict[str, Any]) -> Tuple[bool, str]:
    """Validate that a state patch is well-formed."""
    if not isinstance(patch, dict):
        return False, f"patch must be dict, got {type(patch).__name__}"
    if not patch:
        return False, "patch is empty"
    try:
        json.dumps(patch)
    except (TypeError, ValueError) as e:
        return False, f"patch is not JSON-serializable: {e}"
    return True, "ok"


# ─── Output invariants ───

def validate_controller_output(output: str) -> Tuple[bool, str, Optional[Dict]]:
    """Validate that controller produced a valid decision.

    Returns (ok, reason, decision_or_none).
    """
    blocks = extract_blocks(output, "agent-lab-decision")
    if not blocks:
        return False, "controller produced no agent-lab-decision block", None

    decision = blocks[-1]
    if "next_agents" not in decision:
        return False, "decision missing 'next_agents' field", None
    if not isinstance(decision["next_agents"], list):
        return False, "decision 'next_agents' must be a list", None

    return True, "ok", decision


def validate_evaluator_output(output: str) -> Tuple[bool, str, Optional[Dict]]:
    """Validate evaluator produced a valid summary."""
    blocks = extract_blocks(output, "agent-lab-summary")
    if not blocks:
        return False, "evaluator produced no agent-lab-summary block", None

    summary = blocks[-1]
    if "should_continue" not in summary:
        return False, "evaluator summary missing 'should_continue' field", None

    return True, "ok", summary


def validate_worker_output(output: str, agent_name: str) -> Tuple[bool, str]:
    """Validate worker produced usable output."""
    if not output or not output.strip():
        return False, f"agent '{agent_name}' produced empty output"
    if len(output.strip()) < 10:
        return False, f"agent '{agent_name}' output too short ({len(output.strip())} chars)"
    return True, "ok"


# ─── Recovery: fix broken output ───

def recover_controller_decision(output: str, available_agents: List[str]) -> Optional[Dict]:
    """Try to recover a decision from free-text controller output.

    If the controller didn't use the structured block, try to extract
    agent names mentioned in the output.
    """
    if not available_agents:
        return None

    output_lower = output.lower()
    mentioned = []
    for name in available_agents:
        if name.lower() in output_lower:
            mentioned.append(name)

    if mentioned:
        return {
            "next_agents": mentioned,
            "reason": "(recovered from free text — controller didn't use structured block)",
        }
    return None


def recover_evaluator_summary(output: str) -> Optional[Dict]:
    """Try to recover evaluation from free-text evaluator output."""
    output_lower = output.lower()

    # Look for stop signals
    stop_signals = ["stop", "done", "complete", "finished", "all goals met", "no more"]
    continue_signals = ["continue", "not done", "issues remain", "needs work", "more work"]

    should_stop = any(s in output_lower for s in stop_signals)
    should_continue = any(s in output_lower for s in continue_signals)

    # Determine quality
    quality = "acceptable"
    if any(w in output_lower for w in ["excellent", "great", "perfect", "good quality"]):
        quality = "good"
    elif any(w in output_lower for w in ["poor", "bad", "broken", "critical", "major issue"]):
        quality = "poor"

    return {
        "quality": quality,
        "should_continue": should_continue and not should_stop,
        "issues": [],
        "reason": "(recovered from free text — evaluator didn't use structured block)",
    }


# ─── Convergence detection ───

def detect_stale_loop(
    state_history: List[Dict],
    window: int = 3,
) -> bool:
    """Detect if the state has stopped changing (loop is stuck).

    Compares the last `window` states. If they're identical, we're stuck.
    """
    if len(state_history) < window:
        return False

    recent = state_history[-window:]

    # Compare by serialization (ignoring _agent_results and iteration)
    def normalize(s):
        cleaned = {k: v for k, v in s.items() if not k.startswith("_") and k != "iteration"}
        return json.dumps(cleaned, sort_keys=True)

    normalized = [normalize(s) for s in recent]
    return len(set(normalized)) == 1


# ─── Repetition penalty ───

def compute_agent_penalties(
    execution_history: List[Dict],
) -> Dict[str, float]:
    """Compute penalties for agents that have run multiple times.

    Returns {agent_name: penalty_score}. Higher = should NOT run again soon.
    """
    run_counts = {}
    failure_counts = {}

    for entry in execution_history:
        name = entry.get("agent_name", "")
        if not name:
            continue
        run_counts[name] = run_counts.get(name, 0) + 1
        if not entry.get("success", True):
            failure_counts[name] = failure_counts.get(name, 0) + 1

    penalties = {}
    for name, count in run_counts.items():
        # Base penalty: increases with each run
        base = count * 0.3
        # Extra penalty for repeated failures
        failures = failure_counts.get(name, 0)
        failure_penalty = failures * 0.5
        penalties[name] = base + failure_penalty

    return penalties
