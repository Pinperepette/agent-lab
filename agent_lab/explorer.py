"""Explorer layer: creative idea generation for projects.

The explorer is a READ-ONLY, IDEA-ONLY layer that proposes high-level
task ideas before the manager decomposes them into executable tasks.

It NEVER:
- Executes code
- Modifies files
- Bypasses acceptance criteria
- Interacts with git
- Writes directly to project state

It produces raw ideas that MUST pass through validate_and_convert_ideas()
before becoming real tasks.
"""

import json
import re
from typing import Any, Dict, List, Optional

from .models import AgentDef
from .project import Task
from .runner import run_agent


# ─── Explorer prompt ───


EXPLORE_PROMPT = """You are a creative technical analyst. Given a high-level goal and project context, propose concrete, actionable task ideas.

GOAL: {goal}

PROJECT CONTEXT:
{context}

RULES:
- Propose 3-8 concrete task ideas
- Each idea must be specific and actionable (NOT vague)
- Think about what would genuinely improve the codebase toward the goal
- Consider: fixes, features, tests, refactoring, documentation, performance
- Include a rationale explaining WHY this task matters
- Suggest which domain adapter fits best (code, web, data, content)

BAD ideas (too vague):
- "Improve code quality"
- "Make it better"
- "Add tests"

GOOD ideas (concrete):
- "Add input validation to POST /users: reject empty name, invalid email format"
- "Introduce Redis caching for GET /products to reduce DB load by ~80%"
- "Split the 500-line auth.py into auth_middleware.py and auth_utils.py"
- "Add rate limiting (100 req/min per IP) to all public API endpoints"

OUTPUT FORMAT (JSON only, no other text):
```json
[
  {{
    "title": "Short, specific title",
    "description": "Detailed description of what to do and how",
    "rationale": "Why this matters — what problem it solves or what it enables",
    "suggested_adapter_type": "code|web|data|content"
  }}
]
```

Read the codebase first to understand the current state, then propose ideas that are relevant to what actually exists."""


def explore_goal(
    goal: str,
    context: Dict[str, Any],
    work_dir: str = ".",
    model: str = "sonnet",
    permission_mode: str = "default",
) -> List[Dict[str, str]]:
    """Propose high-level task ideas for a goal. READ-ONLY, no side effects.

    Returns a list of idea dicts, each with:
    - title: short description
    - description: detailed what/how
    - rationale: why this matters
    - suggested_adapter_type: code|web|data|content
    """
    agent = AgentDef(
        name="explorer",
        role="Propose concrete, actionable task ideas for a project goal",
        mode="report",
        model=model,
        effort="high",
        timeout=120,
    )

    # Build context string from project context
    context_lines = []
    facts = context.get("facts", [])
    if facts:
        context_lines.append("Known facts:")
        for f in facts[-10:]:
            context_lines.append(f"  - {f}")

    open_issues = context.get("open_issues", [])
    if open_issues:
        context_lines.append("Open issues:")
        for i in open_issues[-5:]:
            context_lines.append(f"  - {i}")

    files_touched = context.get("files_touched", [])
    if files_touched:
        context_lines.append(f"Files already touched: {', '.join(files_touched[-10:])}")

    context_text = "\n".join(context_lines) if context_lines else "(no prior context — fresh project)"

    prompt = EXPLORE_PROMPT.format(goal=goal, context=context_text)

    result = run_agent(
        agent=agent,
        task=prompt,
        work_dir=work_dir,
        permission_mode=permission_mode,
    )

    if not result.success:
        return []

    return _parse_ideas(result.output)


def _parse_ideas(output: str) -> List[Dict[str, str]]:
    """Extract idea list from explorer output."""
    json_match = re.search(r'```(?:json)?\s*\n(.*?)```', output, re.DOTALL)
    raw = json_match.group(1).strip() if json_match else output.strip()

    bracket_start = raw.find('[')
    bracket_end = raw.rfind(']')
    if bracket_start >= 0 and bracket_end > bracket_start:
        raw = raw[bracket_start:bracket_end + 1]

    try:
        items = json.loads(raw)
    except json.JSONDecodeError:
        return []

    if not isinstance(items, list):
        return []

    ideas = []
    for item in items:
        if not isinstance(item, dict):
            continue
        # Require at minimum title and description
        if not item.get("title") or not item.get("description"):
            continue
        ideas.append({
            "title": str(item["title"]),
            "description": str(item["description"]),
            "rationale": str(item.get("rationale", "")),
            "suggested_adapter_type": str(item.get("suggested_adapter_type", "code")),
        })

    return ideas


# ─── Idea validation and conversion ───


VALIDATE_PROMPT = """You are a task planner. Convert these raw ideas into concrete, executable tasks.

PROJECT GOAL: {goal}

RAW IDEAS:
{ideas_text}

RULES:
- Discard ideas that are too vague, duplicate, or not relevant to the goal
- Convert each surviving idea into a proper task with:
  - Concrete acceptance_criteria (machine-checkable where possible)
  - Correct adapter_type
  - Dependencies if needed (use task IDs: task-001, task-002, etc.)
  - goal_type: fix | build | test
- Keep 2-6 tasks maximum
- Acceptance criteria must be verifiable, not vague

OUTPUT FORMAT (JSON only, no other text):
```json
[
  {{
    "title": "Task title",
    "description": "What to do",
    "acceptance_criteria": ["pytest passes", "file exists"],
    "files_expected": [],
    "depends_on": [],
    "goal_type": "fix|build|test",
    "adapter_type": "code|web|data|content",
    "from_idea": "Original idea title (for traceability)"
  }}
]
```"""


def validate_and_convert_ideas(
    ideas: List[Dict[str, str]],
    goal: str,
    work_dir: str = ".",
    model: str = "sonnet",
    permission_mode: str = "default",
) -> List[Task]:
    """Convert raw explorer ideas into proper Task objects.

    Filters low-quality ideas, adds acceptance criteria, assigns adapters.
    Uses a single LLM call for conversion.

    Returns empty list if validation fails (caller should fall back to
    normal decomposition).
    """
    if not ideas:
        return []

    agent = AgentDef(
        name="validator",
        role="Convert raw ideas into concrete tasks with acceptance criteria",
        mode="report",
        model=model,
        effort="medium",
        timeout=90,
    )

    ideas_text = "\n".join(
        f"  {i+1}. [{idea['suggested_adapter_type']}] {idea['title']}\n"
        f"     {idea['description']}\n"
        f"     Rationale: {idea['rationale']}"
        for i, idea in enumerate(ideas)
    )

    prompt = VALIDATE_PROMPT.format(goal=goal, ideas_text=ideas_text)

    result = run_agent(
        agent=agent,
        task=prompt,
        work_dir=work_dir,
        permission_mode=permission_mode,
    )

    if not result.success:
        return []

    return _parse_validated_tasks(result.output)


def _parse_validated_tasks(output: str) -> List[Task]:
    """Parse validated tasks from the converter output."""
    json_match = re.search(r'```(?:json)?\s*\n(.*?)```', output, re.DOTALL)
    raw = json_match.group(1).strip() if json_match else output.strip()

    bracket_start = raw.find('[')
    bracket_end = raw.rfind(']')
    if bracket_start >= 0 and bracket_end > bracket_start:
        raw = raw[bracket_start:bracket_end + 1]

    try:
        items = json.loads(raw)
    except json.JSONDecodeError:
        return []

    if not isinstance(items, list):
        return []

    tasks = []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        if not item.get("title"):
            continue

        task_id = f"task-{i + 1:03d}"

        # Parse depends_on
        deps = []
        for dep in item.get("depends_on", []):
            if isinstance(dep, int):
                deps.append(f"task-{dep:03d}")
            elif isinstance(dep, str) and dep.startswith("task-"):
                deps.append(dep)

        # Ensure acceptance criteria exist
        criteria = item.get("acceptance_criteria", [])
        if not criteria:
            criteria = ["task completes without errors"]

        # Validate adapter_type
        adapter_type = item.get("adapter_type", "code")
        if adapter_type not in ("code", "web", "data", "content"):
            adapter_type = "code"

        tasks.append(Task(
            id=task_id,
            title=item["title"],
            description=item.get("description", ""),
            acceptance_criteria=criteria,
            files_expected=item.get("files_expected", []),
            depends_on=deps,
            goal_type=item.get("goal_type", "build"),
            adapter_type=adapter_type,
        ))

    return tasks


# ─── Closed-loop feedback: generate follow-up tasks from results ───


FOLLOWUP_PROMPT = """You are analyzing the result of a completed task to determine what should happen next.

PROJECT GOAL: {goal}

COMPLETED TASK: {task_title}
RESULT: {result_status}
SUMMARY: {summary}
FILES MODIFIED: {files_modified}
ISSUES FOUND: {issues}
CONFIDENCE: {confidence}

PROJECT PROGRESS:
- Tasks done: {done_count}/{total_count}
- Open issues: {open_issues}
- Facts learned: {facts}

Based on this result, should any follow-up tasks be created?

RULES:
- Only propose follow-ups if genuinely needed (don't create busywork)
- If the task succeeded with high confidence and no issues, return empty array
- If issues were found, propose tasks to address them
- If the task revealed new problems, propose tasks for those
- If tests are missing for new code, propose a test task
- Keep it to 0-3 follow-up tasks maximum
- Each follow-up must have concrete acceptance_criteria

OUTPUT FORMAT (JSON only, no other text):
```json
[
  {{
    "title": "Follow-up task title",
    "description": "What to do",
    "rationale": "Why this follow-up is needed based on the result",
    "acceptance_criteria": ["concrete criterion"],
    "goal_type": "fix|build|test",
    "adapter_type": "code|web|data|content"
  }}
]
```

If no follow-ups are needed, return an empty array: []"""


def generate_followup_tasks(
    task: "Task",
    project: "Project",
    work_dir: str = ".",
    model: str = "sonnet",
    permission_mode: str = "default",
) -> List[Task]:
    """Generate follow-up tasks based on execution results. READ-ONLY.

    Called after each task completes to close the feedback loop.
    Returns new Task objects (already validated with criteria).
    Returns empty list if no follow-ups needed.
    """
    if not task.result:
        return []

    # High confidence success with no issues = no follow-up needed
    if (task.result.success and task.confidence >= 0.9
            and not task.result.issues_found):
        return []

    agent = AgentDef(
        name="followup-analyzer",
        role="Analyze task results and propose necessary follow-up tasks",
        mode="report",
        model=model,
        effort="medium",
        timeout=60,
    )

    done_count = sum(1 for t in project.tasks if t.status == "done")
    total_count = len(project.tasks)
    ctx = project.context

    prompt = FOLLOWUP_PROMPT.format(
        goal=project.goal,
        task_title=task.title,
        result_status="SUCCESS" if task.result.success else "FAILED",
        summary=task.result.summary,
        files_modified=", ".join(task.result.files_modified) or "(none)",
        issues="; ".join(task.result.issues_found[:5]) or "(none)",
        confidence=f"{task.confidence:.0%}",
        done_count=done_count,
        total_count=total_count,
        open_issues="; ".join(ctx.get("open_issues", [])[-5:]) or "(none)",
        facts="; ".join(ctx.get("facts", [])[-5:]) or "(none)",
    )

    result = run_agent(
        agent=agent,
        task=prompt,
        work_dir=work_dir,
        permission_mode=permission_mode,
    )

    if not result.success:
        return []

    return _parse_followup_tasks(result.output)


def _parse_followup_tasks(output: str) -> List[Task]:
    """Parse follow-up tasks from analyzer output."""
    json_match = re.search(r'```(?:json)?\s*\n(.*?)```', output, re.DOTALL)
    raw = json_match.group(1).strip() if json_match else output.strip()

    bracket_start = raw.find('[')
    bracket_end = raw.rfind(']')
    if bracket_start >= 0 and bracket_end > bracket_start:
        raw = raw[bracket_start:bracket_end + 1]

    try:
        items = json.loads(raw)
    except json.JSONDecodeError:
        return []

    if not isinstance(items, list):
        return []

    tasks = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if not item.get("title"):
            continue

        criteria = item.get("acceptance_criteria", [])
        if not criteria:
            criteria = ["task completes without errors"]

        adapter_type = item.get("adapter_type", "code")
        if adapter_type not in ("code", "web", "data", "content"):
            adapter_type = "code"

        # IDs will be assigned by the caller (manager) based on current task count
        tasks.append(Task(
            id="",  # Assigned by caller
            title=item["title"],
            description=item.get("description", ""),
            acceptance_criteria=criteria,
            goal_type=item.get("goal_type", "build"),
            adapter_type=adapter_type,
        ))

    return tasks[:3]  # Cap at 3 follow-ups
