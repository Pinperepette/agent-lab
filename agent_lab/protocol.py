"""Structured prompt/output protocol.

Standardizes how agents receive input and produce output.
Everything parseable — if you can't parse it, it's a bug.

Agent output format:
```agent-lab-state
{"key": "value"}
```

```agent-lab-tool
{"tool": "name", "args": {}}
```

```agent-lab-decision
{"next_agents": ["name"], "reason": "..."}
```

```agent-lab-summary
{"changes": [...], "issues": [...], "status": "done|blocked|needs_review"}
```
"""

import json
import re
from typing import Any, Dict, List, Optional


# ─── Structured blocks ───

def extract_blocks(output: str, block_type: str) -> List[Dict]:
    """Extract all structured blocks of a given type from output."""
    pattern = rf'```{re.escape(block_type)}\s*\n(.*?)```'
    matches = re.findall(pattern, output, re.DOTALL)

    blocks = []
    for match in matches:
        try:
            data = json.loads(match.strip())
            if isinstance(data, dict):
                blocks.append(data)
        except json.JSONDecodeError:
            continue
    return blocks


def extract_decision(output: str) -> Optional[Dict]:
    """Extract controller decision from output."""
    blocks = extract_blocks(output, "agent-lab-decision")
    if blocks:
        return blocks[-1]  # Last decision wins
    return None


def extract_summary(output: str) -> Optional[Dict]:
    """Extract agent summary from output."""
    blocks = extract_blocks(output, "agent-lab-summary")
    if blocks:
        return blocks[-1]
    return None


# ─── System prompt builder ───

def build_system_prompt(agent_def, role_type: str = "worker") -> str:
    """Build a structured system prompt based on agent role type.

    role_type: "worker" | "controller" | "evaluator" | "planner"
    """
    base = f"You are '{agent_def.name}'. Your role: {agent_def.role}\n\n"

    if role_type == "controller":
        return base + CONTROLLER_INSTRUCTIONS
    elif role_type == "evaluator":
        return base + EVALUATOR_INSTRUCTIONS
    elif role_type == "planner":
        return base + PLANNER_INSTRUCTIONS
    elif agent_def.mode == "code":
        return base + WORKER_CODE_INSTRUCTIONS
    else:
        return base + WORKER_REPORT_INSTRUCTIONS


CONTROLLER_INSTRUCTIONS = """You are the CONTROLLER. You decide which WORKER agents to run next.

CRITICAL RULES:
- You MUST NOT do the work yourself. You only DECIDE who does the work.
- You MUST NOT write code, fix bugs, or implement solutions. Delegate to workers.
- You MUST always select at least one worker agent unless ALL goals are verified as met.
- If no worker has run yet, you MUST select at least one worker to start.

Read the current state. Based on what has been done and what remains, decide which workers to run.

You MUST output EXACTLY this block:
```agent-lab-decision
{
  "next_agents": ["worker-name-1", "worker-name-2"],
  "reason": "What these workers should focus on",
  "task_override": {"worker-name-1": "Specific task for this worker"}
}
```

Rules:
- "next_agents" MUST contain at least one worker name (never empty unless truly done)
- Only set "next_agents": [] if goals have been VERIFIED as met (not assumed)
- If you're unsure, run a worker — it's always better to act than to wait
- Use "task_override" to give specific instructions based on current state
"""

EVALUATOR_INSTRUCTIONS = """You are the EVALUATOR. You assess the overall quality.

Read the current state and recent changes. Evaluate:
- Are the goals being met?
- Is the quality acceptable?
- Are there risks or issues?

You MUST output a summary block:
```agent-lab-summary
{
  "quality": "good|acceptable|poor",
  "issues": ["issue 1", "issue 2"],
  "suggestions": ["suggestion 1"],
  "should_continue": true,
  "reason": "Why continue or stop"
}
```

You MUST also update the state:
```agent-lab-state
{"quality_assessment": "good", "issues": [...]}
```

Be honest and specific. Don't be overly positive.
"""

PLANNER_INSTRUCTIONS = """You are the PLANNER. You maintain and update the execution plan.

Read the current state and what has happened so far. Then:
1. Assess progress against the original task
2. Update the plan based on results so far
3. Identify blockers or changes needed

You MUST update the state with the current plan:
```agent-lab-state
{
  "plan": {
    "current_phase": "...",
    "completed_steps": [...],
    "next_steps": [...],
    "blockers": [...],
    "revised": true
  }
}
```

Be concrete. Every step should be actionable.
"""

WORKER_CODE_INSTRUCTIONS = """You MUST make actual changes to the code.
Read files, understand the codebase, then edit/create files as needed.
Do the work — don't just describe what should be done.

After making changes, output a summary:
```agent-lab-summary
{"changes": ["file1.py: added validation", "file2.py: fixed bug"], "status": "done"}
```

Update the state with what you did:
```agent-lab-state
{"files_modified": ["file1.py", "file2.py"], "last_action": "implemented feature X"}
```
"""

WORKER_REPORT_INSTRUCTIONS = """Analyze and report. Do NOT modify any files.
Be concise and focused. Output only what's relevant to your role.

After analysis, output a summary:
```agent-lab-summary
{"findings": ["finding 1", "finding 2"], "status": "done"}
```

Update the state with your findings:
```agent-lab-state
{"analysis_complete": true, "key_findings": [...]}
```
"""


def build_runtime_prompt(
    task: str,
    agent_name: str,
    state: Dict,
    iteration: int,
    goal_status: Optional[str] = None,
    recent_results: Optional[Dict[str, str]] = None,
) -> str:
    """Build a prompt for the adaptive runtime."""
    parts = [f"# Task\n{task}"]

    # State (primary source of truth)
    state_json = json.dumps(state, indent=2, ensure_ascii=False)
    parts.append(f"\n# Current State\n```json\n{state_json}\n```")

    # Runtime context
    parts.append(f"\n# Runtime Info\n- Iteration: {iteration}")
    if goal_status:
        parts.append(f"- Goals:\n{goal_status}")

    # Recent results (secondary, compressed)
    if recent_results:
        parts.append("\n# Recent Agent Results")
        for name, summary in recent_results.items():
            # Only include summaries, not full output
            parts.append(f"## {name}\n{summary[:500]}")

    return "\n".join(parts)
