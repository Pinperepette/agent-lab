"""Management layer: orchestrates multiple adaptive runs for a project.

The manager is NOT an LLM agent. It's Python code that:
1. Decomposes goals into tasks with behavioral acceptance criteria
2. Takes git snapshots before each task for rollback
3. Reviews with hard signals + contradiction detection + LLM
4. Smart retry with failure diagnosis (not blind repeat)
5. Strategic decisions: skip/downgrade expensive tasks, budget-aware
6. Auto-debug: after 2 failures, creates analysis task before retry
7. Cost tracking per task and cumulative

LLM calls are made via run_agent() with report-mode agents (single calls).
Everything else is deterministic Python.
"""

import json
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .models import AgentDef, TeamDef
from .project import (
    ExecutionRecord, Project, Task, TaskResult,
    save_project,
)
from .adapters import TaskAdapter, get_adapter
from .runner import AgentResult, run_agent
from .runtime import run_team_adaptive


# ─── Goal decomposition ───


DECOMPOSE_PROMPT = """You are a task planner. Given a high-level goal and a codebase, break it down into concrete, ordered tasks.

GOAL: {goal}

RULES:
- Each task must be a single, concrete unit of work that can be done in one coding session
- Tasks should be ordered: earlier tasks should not depend on later ones
- Keep it minimal: 2-6 tasks maximum
- Each task MUST have machine-checkable acceptance_criteria
- Include files_expected where you know them
- Use depends_on to reference task IDs (task-001, task-002, etc.)
- For goal_type use: "fix" (bug fixes), "build" (new code), "test" (write tests), "research" (analysis, research, recommendations — no file changes required)
- For adapter_type, choose the domain:
  "code" = general code tasks (pytest, file checks)
  "web" = HTTP/API tasks (endpoint behavior, status codes)
  "data" = data pipeline tasks (DataFrame, CSV, metrics)
  "content" = documentation/content tasks (length, structure)

ACCEPTANCE CRITERIA TYPES:
1. Command-based: "pytest tests/test_api.py passes", "python -m myapp --check"
2. File existence: "file src/auth.py exists"
3. Behavioral: specify as a test scenario the developer MUST write and verify:
   "POST /users with invalid email returns 400"
   "login with wrong password returns 401 and error message"
   "rate limiter blocks after 100 requests per minute"

IMPORTANT:
- For API/behavior tasks: use behavioral criteria, NOT just "tests pass"
- Behavioral criteria = what the code must DO, not what files must exist
- The developer will write a test for each behavioral criterion and verify it passes

OUTPUT FORMAT (JSON only, no other text):
```json
[
  {{
    "title": "Short task title",
    "description": "What specifically to do, including file paths if known",
    "acceptance_criteria": [
      "pytest tests/test_api.py passes",
      "POST /users with empty name returns 400",
      "file src/validators.py exists"
    ],
    "files_expected": ["src/validators.py"],
    "depends_on": [],
    "goal_type": "fix|build|test",
    "adapter_type": "code|web|data|content"
  }}
]
```

Read the codebase first to understand the current state before planning."""


def decompose_goal(
    goal: str,
    work_dir: str,
    model: str = "sonnet",
    permission_mode: str = "default",
) -> List[Task]:
    """Break a goal into tasks using a single Claude call."""
    agent = AgentDef(
        name="planner",
        role="Break down the goal into concrete tasks with behavioral acceptance criteria",
        mode="report",
        model=model,
        effort="high",
        timeout=120,
    )

    prompt = DECOMPOSE_PROMPT.format(goal=goal)
    result = run_agent(
        agent=agent,
        task=prompt,
        work_dir=work_dir,
        permission_mode=permission_mode,
    )

    if not result.success:
        return [Task(
            id="task-001",
            title=goal[:80],
            description=goal,
            goal_type="build",
            acceptance_criteria=["task completes without errors"],
        )]

    return _parse_tasks(result.output)


def _parse_tasks(output: str) -> List[Task]:
    """Extract task list from Claude's output."""
    json_match = re.search(r'```(?:json)?\s*\n(.*?)```', output, re.DOTALL)
    raw = json_match.group(1).strip() if json_match else output.strip()

    bracket_start = raw.find('[')
    bracket_end = raw.rfind(']')
    if bracket_start >= 0 and bracket_end > bracket_start:
        raw = raw[bracket_start:bracket_end + 1]

    try:
        items = json.loads(raw)
    except json.JSONDecodeError:
        return [Task(
            id="task-001",
            title="Execute goal",
            description=output[:500],
            goal_type="build",
            acceptance_criteria=["task completes without errors"],
        )]

    tasks = []
    for i, item in enumerate(items):
        task_id = f"task-{i + 1:03d}"
        deps = []
        for dep in item.get("depends_on", []):
            if isinstance(dep, int):
                deps.append(f"task-{dep:03d}")
            elif isinstance(dep, str) and dep.startswith("task-"):
                deps.append(dep)

        criteria = item.get("acceptance_criteria", [])
        if not criteria:
            criteria = ["task completes without errors"]

        # adapter_type: use explicit value from decomposition, or fallback to auto-detect
        adapter_type = item.get("adapter_type", "")
        if adapter_type not in ("code", "web", "data", "content"):
            adapter_type = "code"  # safe default

        # Auto-detect research tasks if decomposer didn't tag them
        goal_type = item.get("goal_type", "build")
        if goal_type not in ("fix", "test", "debug", "research"):
            goal_type = _infer_goal_type(
                item.get("title", ""),
                item.get("description", ""),
                criteria,
            )

        tasks.append(Task(
            id=task_id,
            title=item.get("title", f"Task {i + 1}"),
            description=item.get("description", ""),
            depends_on=deps,
            goal_type=goal_type,
            adapter_type=adapter_type,
            acceptance_criteria=criteria,
            files_expected=item.get("files_expected", []),
        ))

    return tasks if tasks else [Task(
        id="task-001",
        title="Execute goal",
        description="Complete the requested goal",
        goal_type="build",
        acceptance_criteria=["task completes without errors"],
    )]


# ─── Task selection (priority-based + strategic) ───


def select_next_task(project: Project) -> Optional[Task]:
    """Pick the highest-priority executable task with deps met.

    Strategic: if budget is tight, prefer cheaper tasks.
    """
    done_ids = project.completed_task_ids()
    project.compute_priorities()

    candidates = []
    for task in project.tasks:
        if not task.is_executable:
            continue
        if all(dep in done_ids for dep in task.depends_on):
            candidates.append(task)

    if not candidates:
        return None

    # If budget is tight, boost priority of tasks that unblock the most
    # and penalize tasks that have already consumed tokens
    if project.tokens_remaining > 0:
        avg_cost = project.cost_per_task_avg
        remaining_tasks = sum(1 for t in project.tasks if t.status == "pending")
        budget_per_task = project.tokens_remaining / max(remaining_tasks, 1)

        for c in candidates:
            if avg_cost > 0 and budget_per_task < avg_cost * 0.5:
                # Budget is very tight: heavily penalize retries
                if c.attempts > 0:
                    c.priority -= 20

    candidates.sort(key=lambda t: t.priority, reverse=True)
    return candidates[0]


# ─── Git branch-per-task isolation ───


def _create_task_branch(work_dir: str, task_id: str, project_name: str) -> str:
    """Create a git branch for this task. Returns branch name or ''."""
    branch = f"agent-lab/{project_name}/{task_id}"
    try:
        # Ensure clean state
        subprocess.run(
            ["git", "add", "-A"], cwd=work_dir,
            capture_output=True, timeout=10,
        )
        status = subprocess.run(
            ["git", "status", "--porcelain"], cwd=work_dir,
            capture_output=True, text=True, timeout=10,
        )
        if status.stdout.strip():
            subprocess.run(
                ["git", "commit", "-m", f"agent-lab: pre-{task_id} checkpoint"],
                cwd=work_dir, capture_output=True, timeout=10,
            )

        # Get current branch to return to later
        current = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=work_dir,
            capture_output=True, text=True, timeout=10,
        )

        # Create and checkout task branch
        subprocess.run(
            ["git", "checkout", "-b", branch], cwd=work_dir,
            capture_output=True, timeout=10,
        )
        return branch
    except (subprocess.TimeoutExpired, OSError, FileNotFoundError):
        pass
    return ""


def _merge_task_branch(work_dir: str, branch: str, main_branch: str) -> bool:
    """Merge task branch back to main. Returns True on success."""
    if not branch:
        return False
    try:
        subprocess.run(
            ["git", "checkout", main_branch], cwd=work_dir,
            capture_output=True, timeout=10,
        )
        result = subprocess.run(
            ["git", "merge", branch, "--no-ff",
             "-m", f"agent-lab: merge {branch}"],
            cwd=work_dir, capture_output=True, text=True, timeout=10,
        )
        if result.returncode == 0:
            # Clean up branch
            subprocess.run(
                ["git", "branch", "-d", branch], cwd=work_dir,
                capture_output=True, timeout=10,
            )
            return True
        else:
            # Merge conflict — abort and stay on main
            subprocess.run(
                ["git", "merge", "--abort"], cwd=work_dir,
                capture_output=True, timeout=10,
            )
            return False
    except (subprocess.TimeoutExpired, OSError, FileNotFoundError):
        return False


def _discard_task_branch(work_dir: str, branch: str, main_branch: str) -> bool:
    """Discard a task branch (rollback). Returns to main, deletes branch."""
    if not branch:
        return False
    try:
        subprocess.run(
            ["git", "checkout", main_branch], cwd=work_dir,
            capture_output=True, timeout=10,
        )
        subprocess.run(
            ["git", "branch", "-D", branch], cwd=work_dir,
            capture_output=True, timeout=10,
        )
        return True
    except (subprocess.TimeoutExpired, OSError, FileNotFoundError):
        return False


def _get_main_branch(work_dir: str) -> str:
    """Get the current branch name before task execution."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=work_dir,
            capture_output=True, text=True, timeout=10,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except (subprocess.TimeoutExpired, OSError, FileNotFoundError):
        pass
    return "main"


# ─── Hard signal checks ───


def _check_hard_signals(
    task: Task,
    record: ExecutionRecord,
    work_dir: str,
) -> Tuple[Dict[str, bool], List[str]]:
    """Run machine-checkable acceptance criteria via adapter. Returns (signals, failures)."""
    # Use task's declared adapter_type (decided at decomposition, not guessed)
    adapter = get_adapter(task.adapter_type)
    signals, failures = adapter.validate(
        task.acceptance_criteria, record.final_state, work_dir,
    )

    # Universal checks (apply to all adapters)

    # Check expected files exist (try multiple locations)
    for fpath in task.files_expected:
        target = Path(work_dir).joinpath(fpath)
        exists = target.exists()
        if not exists:
            # Try absolute path
            exists = Path(fpath).exists()
        if not exists:
            # Try searching by filename in work_dir
            fname = Path(fpath).name
            found = [f for f in Path(work_dir).rglob(fname) if '.agent-lab-' not in str(f)]
            exists = bool(found)
        if not exists:
            # Try searching in home directory (agent sometimes writes there)
            home = Path.home()
            found = [f for f in home.glob(Path(fpath).name) if f.is_file()]
            if found:
                # Move the file to where it should be
                correct_path = Path(work_dir).joinpath(fpath)
                correct_path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    import shutil
                    shutil.move(str(found[0]), str(correct_path))
                    exists = True
                except Exception:
                    exists = True  # File exists but couldn't move — still count it
        signals[f"file:{fpath}"] = exists
        if not exists:
            failures.append(f"Expected file missing: {fpath}")

    # Check state signals
    state = record.final_state
    if state.get("tests_passed") is not None:
        signals["tests_passed"] = bool(state["tests_passed"])
        if not state["tests_passed"]:
            failures.append("Tests did not pass")

    # Check if any files were modified — ONLY if task explicitly expects files
    if task.goal_type in ("fix", "build") and task.files_expected:
        has_changes = bool(state.get("files_modified"))
        signals["has_changes"] = has_changes
        if not has_changes:
            failures.append("No files were modified")

    return signals, failures


def _criterion_to_command(criterion: str) -> Optional[str]:
    """Convert an acceptance criterion to a runnable command.

    Delegates to CodeAdapter for now. For other domains, the adapter
    handles validation directly in its validate() method.
    """
    from .adapters import CodeAdapter
    adapter = CodeAdapter()
    return adapter._to_command(criterion)


# ─── Contradiction detection ───


def _detect_contradictions(
    task: Task,
    record: ExecutionRecord,
    work_dir: str,
) -> List[str]:
    """Detect suspicious patterns that suggest false success.

    Returns list of warnings (empty = no contradictions).
    """
    warnings = []
    state = record.final_state

    # 1. Code changed a lot but tests unchanged
    code_files = [f for f in state.get("files_modified", [])
                  if not f.startswith("test") and not f.startswith("tests/")]
    test_files = [f for f in state.get("files_modified", [])
                  if f.startswith("test") or f.startswith("tests/")]

    if len(code_files) >= 3 and len(test_files) == 0:
        warnings.append(
            f"SUSPICIOUS: {len(code_files)} source files changed but no test files "
            "were modified or created. Tests may not cover the changes."
        )

    # 2. Tests pass but task was supposed to fix something and no code changed
    if task.goal_type == "fix" and state.get("tests_passed") and not code_files:
        warnings.append(
            "SUSPICIOUS: task was to fix a bug, tests pass, but no source code was changed. "
            "The fix may not have been applied."
        )

    # 3. Very fast execution on a complex task (< 10s for build tasks)
    if task.goal_type == "build" and record.duration < 10 and record.iterations <= 1:
        warnings.append(
            f"SUSPICIOUS: build task completed in {record.duration:.1f}s with {record.iterations} "
            "iteration. This may indicate the task was skipped or trivially resolved."
        )

    # 4. Agent reported success but exit codes suggest failure
    failed_agents = [
        ar for ar in record.agent_results
        if not ar.get("success", True)
    ]
    if failed_agents and state.get("done"):
        warnings.append(
            f"SUSPICIOUS: {len(failed_agents)} agent(s) failed but state reports done=true. "
            "Final state may not reflect actual results."
        )

    # 5. Large number of issues in state but marked as done
    issues = state.get("issues", [])
    if len(issues) >= 3 and state.get("done"):
        warnings.append(
            f"SUSPICIOUS: {len(issues)} issues recorded in state but task marked done. "
            f"Issues: {'; '.join(str(i) for i in issues[:3])}"
        )

    return warnings


# ─── Diff-aware tracking ───


def _get_git_diff_summary(work_dir: str) -> str:
    """Get a concise summary of git changes since last commit."""
    try:
        result = subprocess.run(
            ["git", "diff", "--stat", "HEAD~1"],
            cwd=work_dir, capture_output=True, text=True, timeout=10,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    except (subprocess.TimeoutExpired, OSError, FileNotFoundError):
        pass
    return ""


def _get_files_changed(work_dir: str) -> List[str]:
    """Get list of files changed in the last commit."""
    try:
        result = subprocess.run(
            ["git", "diff", "--name-only", "HEAD~1"],
            cwd=work_dir, capture_output=True, text=True, timeout=10,
        )
        if result.returncode == 0:
            return [f for f in result.stdout.strip().split("\n") if f]
    except (subprocess.TimeoutExpired, OSError, FileNotFoundError):
        pass
    return []


# ─── Team building ───


def build_team_for_task(task: Task, project: Project) -> TeamDef:
    """Create a TeamDef for executing a single task."""
    config = project.config

    # Build structured context (bounded, not free-form dump)
    context_lines = [f"PROJECT GOAL: {project.goal}", ""]

    # Project facts (structured, bounded)
    facts = project.context.get("facts", [])
    if facts:
        context_lines.append("KNOWN FACTS:")
        for fact in facts[-10:]:
            context_lines.append(f"  - {fact}")
        context_lines.append("")

    # Open issues
    open_issues = project.context.get("open_issues", [])
    if open_issues:
        context_lines.append("OPEN ISSUES:")
        for issue in open_issues[-5:]:
            context_lines.append(f"  - {issue}")
        context_lines.append("")

    # Completed tasks (summary only)
    completed = [t for t in project.tasks if t.status == "done" and t.result]
    if completed:
        context_lines.append("COMPLETED TASKS:")
        for ct in completed:
            context_lines.append(f"  - {ct.title}: {ct.result.summary[:100]}")
        context_lines.append("")

    # Files touched
    files_touched = project.context.get("files_touched", [])
    if files_touched:
        context_lines.append(f"FILES TOUCHED SO FAR: {', '.join(files_touched[-15:])}")
        context_lines.append("")

    # Working directory (CRITICAL: agent must write files here)
    context_lines.append(f"WORKING DIRECTORY: {project.work_dir}")
    context_lines.append("IMPORTANT: All files MUST be created inside the working directory above. Do NOT write files to your home directory or any other location.")
    context_lines.append("")

    # Current task
    context_lines.append(f"CURRENT TASK: {task.title}")
    context_lines.append(task.description)

    # Acceptance criteria — split into automated vs behavioral via adapter
    adapter = get_adapter(task.adapter_type)
    cmd_criteria = []
    behavioral_criteria = []
    for ac in task.acceptance_criteria:
        classification = adapter.classify_criterion(ac)
        if classification == "automated":
            cmd_criteria.append(ac)
        else:
            behavioral_criteria.append(ac)

    if cmd_criteria:
        context_lines.append("")
        context_lines.append("ACCEPTANCE CRITERIA (automated checks, MUST pass):")
        for ac in cmd_criteria:
            context_lines.append(f"  - {ac}")

    if behavioral_criteria:
        context_lines.append("")
        context_lines.append("BEHAVIORAL REQUIREMENTS (you MUST write a test for each and verify it passes):")
        for ac in behavioral_criteria:
            context_lines.append(f"  - {ac}")

    # Retry context
    if task.failure_reasons:
        context_lines.append("")
        context_lines.append("PREVIOUS ATTEMPT FAILED. Issues to address:")
        for reason in task.failure_reasons[-3:]:
            context_lines.append(f"  - {reason}")
        context_lines.append("Fix these specific issues. Do NOT repeat the same approach.")

    full_task = "\n".join(context_lines)

    workers = _build_workers(task, config.model)

    verify_cmd = _build_verify_command(task)
    if verify_cmd:
        for w in workers:
            if w.name == "developer":
                w.verify_command = verify_cmd
                break

    # Decide complexity: simple tasks skip controller/evaluator
    is_simple = _is_simple_task(task)

    if is_simple:
        # FAST PATH: pipeline with just the worker(s), no controller/evaluator loop
        return TeamDef(
            name=f"project-{project.name}-{task.id}",
            task=full_task,
            agents=workers,
            work_dir=project.work_dir,
            strategy="pipeline",
        )
    else:
        # FULL PATH: adaptive loop with controller + workers + goals
        agents = [
            AgentDef(
                name="controller",
                role="Decide which agents to run next based on current state and goals",
                mode="report",
                model=config.model,
                effort="low",
            ),
            *workers,
        ]

        goals = _build_goals(task)

        return TeamDef(
            name=f"project-{project.name}-{task.id}",
            task=full_task,
            agents=agents,
            work_dir=project.work_dir,
            strategy="adaptive",
            system_agents={"controller": "controller"},
            goals=goals,
            stop={
                "max_iterations": config.max_iterations_per_task,
                "max_duration": config.max_duration_per_task,
                "max_consecutive_failures": 2,
            },
            shared_state={
                "plan": {},
                "files_modified": [],
                "tests_passed": None,
                "issues": [],
                "decisions": [],
                "done": None,
            },
            budget_tokens=config.budget_tokens_per_task,
        )


def _infer_goal_type(title: str, description: str, criteria: List[str]) -> str:
    """Auto-detect goal_type from task content.

    Returns 'research' for analysis/report tasks, 'build' for everything else.
    """
    text = f"{title} {description} {' '.join(criteria)}".lower()

    # Research indicators: questions, analysis, recommendations, URLs to read
    research_keywords = [
        "analiz", "research", "consiglia", "sugger", "recommend", "review",
        "cerca", "search", "find", "leggi", "read", "fetch", "scrape",
        "report", "summary", "riassun", "spieg", "explain", "compare",
        "confronta", "valuta", "evaluate", "assess", "investiga",
        "feed.xml", "rss", "blog", "articol",
    ]

    # If the task mentions URLs to read or analysis keywords, it's research
    has_url = "http://" in text or "https://" in text
    has_research = any(kw in text for kw in research_keywords)

    # If criteria don't mention files or tests, it's likely research
    criteria_text = " ".join(criteria).lower()
    needs_files = any(kw in criteria_text for kw in [
        "file ", "pytest", "test", "exists", "created", "modified",
    ])

    if (has_url and has_research) or (has_research and not needs_files):
        return "research"

    return "build"


def _is_simple_task(task: Task) -> bool:
    """Determine if a task is simple enough to skip controller/evaluator.

    Simple = one worker, few criteria, no complex dependencies.
    Saves 2-3 LLM calls (~60-90 seconds) per simple task.
    """
    # Debug and research tasks are always simple
    if task.goal_type in ("debug", "research"):
        return True

    # Fix and test tasks with few criteria are simple
    if task.goal_type in ("fix", "test") and len(task.acceptance_criteria) <= 3:
        return True

    # Build tasks with only basic criteria are simple
    if task.goal_type == "build" and len(task.acceptance_criteria) <= 2:
        return True

    # Tasks with no acceptance criteria are simple
    if not task.acceptance_criteria or task.acceptance_criteria == ["task completes without errors"]:
        return True

    # Retries are simple — we already know what to do
    if task.failure_reasons:
        return True

    return False


def _build_verify_command(task: Task) -> Optional[str]:
    """Extract a verify command from acceptance criteria via adapter."""
    adapter = get_adapter(task.adapter_type)
    return adapter.get_verify_command(task.acceptance_criteria)


def _build_workers(task: Task, model: str) -> List[AgentDef]:
    """Create worker agents based on task type."""
    if task.goal_type == "fix":
        return [
            AgentDef(
                name="developer",
                role="Read the code, find the bug, fix it. Run tests to verify.",
                mode="code",
                model=model,
            ),
        ]
    elif task.goal_type == "test":
        return [
            AgentDef(
                name="developer",
                role="Write and run tests. Fix any failures.",
                mode="code",
                model=model,
            ),
        ]
    elif task.goal_type == "research":
        return [
            AgentDef(
                name="researcher",
                role=(
                    "Research and analyze the topic. Use Bash to fetch web content: "
                    "python -c \"from agent_lab.web_tools import search; print(search('query'))\" for web search, "
                    "python -c \"from agent_lab.web_tools import fetch; print(fetch('url'))\" to read pages. "
                    "Write your findings and recommendations to a file."
                ),
                mode="code",
                model=model,
            ),
        ]
    elif task.goal_type == "debug":
        # Special debug agent: analyze-only, no code changes
        return [
            AgentDef(
                name="debugger",
                role=(
                    "Analyze why previous attempts failed. "
                    "Read the code, check test outputs, identify the root cause. "
                    "Do NOT fix anything — only diagnose and report."
                ),
                mode="report",
                model=model,
                effort="high",
            ),
        ]
    else:  # build / generic
        return [
            AgentDef(
                name="developer",
                role="Implement the solution. Read existing code first, then make changes.",
                mode="code",
                model=model,
            ),
            AgentDef(
                name="tester",
                role="Write tests and verify the implementation works correctly.",
                mode="code",
                model=model,
            ),
        ]


def _build_goals(task: Task) -> List[Dict]:
    """Create adaptive goals based on task type."""
    if task.goal_type == "test":
        return [
            {"type": "state_equals", "key": "tests_passed", "value": True},
        ]
    if task.goal_type == "debug":
        # Debug tasks just need to produce analysis
        return [
            {"type": "state_not_empty", "key": "plan"},
        ]
    return [
        {"type": "state_equals", "key": "done", "value": True},
    ]


# ─── Execution review (hard signals + contradiction detection + LLM) ───


REVIEW_PROMPT = """You are reviewing the result of a task execution.

TASK: {task_title}
DESCRIPTION: {task_description}

ACCEPTANCE CRITERIA:
{acceptance_criteria}

HARD SIGNAL CHECK RESULTS:
{hard_signals}

CONTRADICTION WARNINGS:
{contradictions}

EXECUTION RESULT:
- Goals met: {goals_met}
- Iterations: {iterations}
- Duration: {duration:.1f}s
- Tokens used: ~{tokens_used}

FINAL STATE:
{final_state}

DIFF SUMMARY:
{diff_summary}

AGENT OUTPUTS SUMMARY:
{agent_summaries}

Assess whether the task was completed successfully.
IMPORTANT:
- If hard signals show failures, the task is NOT successful regardless of agent output.
- If contradictions are detected, investigate — do NOT blindly trust "tests pass".
- Report specific failure diagnosis, not generic statements.

OUTPUT FORMAT (JSON only, no other text):
```json
{{
  "success": true/false,
  "summary": "What was accomplished (1-2 sentences)",
  "files_modified": ["list", "of", "files"],
  "tests_passed": true/false/null,
  "issues_found": ["specific issues remaining"],
  "facts_learned": ["new facts about the codebase discovered"],
  "needs_replan": false,
  "replan_reason": "",
  "failure_diagnosis": "if failed: specific reason WHY, not just 'it failed'"
}}
```"""


class ReviewResult:
    def __init__(
        self, success: bool, result: TaskResult, needs_replan: bool,
        feedback: str, failure_diagnosis: str = "",
        facts_learned: Optional[List[str]] = None,
        contradictions: Optional[List[str]] = None,
    ):
        self.success = success
        self.result = result
        self.needs_replan = needs_replan
        self.feedback = feedback
        self.failure_diagnosis = failure_diagnosis
        self.facts_learned = facts_learned or []
        self.contradictions = contradictions or []


def review_execution(
    task: Task,
    record: ExecutionRecord,
    project: Project,
) -> ReviewResult:
    """Review with hard signals + contradiction detection + LLM assessment."""
    work_dir = project.work_dir

    # 1. Hard signal checks
    hard_signals, hard_failures = _check_hard_signals(task, record, work_dir)

    # 2. Contradiction detection
    contradictions = _detect_contradictions(task, record, work_dir)

    # 3. Diff summary
    diff_summary = _get_git_diff_summary(work_dir)

    # 4. Fast-path success: signals pass, goals met, no contradictions
    if not hard_failures and record.goals_met and not contradictions:
        files = _get_files_changed(work_dir) or record.final_state.get("files_modified", [])
        return ReviewResult(
            success=True,
            result=TaskResult(
                success=True,
                summary="All acceptance criteria passed",
                files_modified=files,
                tests_passed=hard_signals.get("tests_passed", None),
                tokens_used=record.tokens_used,
                duration=record.duration,
            ),
            needs_replan=False,
            feedback="",
        )

    # 5. Fast-path fail: hard failures AND goals not met
    if hard_failures and not record.goals_met:
        return ReviewResult(
            success=False,
            result=TaskResult(
                success=False,
                summary=f"Failed: {'; '.join(hard_failures[:3])}",
                files_modified=record.final_state.get("files_modified", []),
                tests_passed=hard_signals.get("tests_passed", None),
                issues_found=hard_failures,
                tokens_used=record.tokens_used,
                duration=record.duration,
            ),
            needs_replan=len(hard_failures) > 2,
            feedback="; ".join(hard_failures[:3]),
            failure_diagnosis="; ".join(hard_failures),
            contradictions=contradictions,
        )

    # 6. Ambiguous: use LLM (contradictions present, or mixed signals)
    agent = AgentDef(
        name="reviewer",
        role="Assess task completion, flag contradictions",
        mode="report",
        model=project.config.model,
        effort="low",
        timeout=60,
    )

    summaries = []
    for ar in record.agent_results:
        name = ar.get("name", "?")
        success = ar.get("success", False)
        output_preview = ar.get("output", "")[:300]
        summaries.append(f"  [{name}] {'OK' if success else 'FAIL'}: {output_preview}")

    hard_signals_text = "\n".join(
        f"  {'PASS' if v else 'FAIL'}: {k}" for k, v in hard_signals.items()
    ) if hard_signals else "  (no automated checks available)"

    criteria_text = "\n".join(
        f"  - {c}" for c in task.acceptance_criteria
    ) if task.acceptance_criteria else "  (none specified)"

    contradictions_text = "\n".join(
        f"  - {c}" for c in contradictions
    ) if contradictions else "  (none detected)"

    prompt = REVIEW_PROMPT.format(
        task_title=task.title,
        task_description=task.description,
        acceptance_criteria=criteria_text,
        hard_signals=hard_signals_text,
        contradictions=contradictions_text,
        goals_met=record.goals_met,
        iterations=record.iterations,
        duration=record.duration,
        tokens_used=record.tokens_used,
        final_state=json.dumps(record.final_state, indent=2),
        diff_summary=diff_summary or "(no git diff available)",
        agent_summaries="\n".join(summaries) if summaries else "(no outputs)",
    )

    result = run_agent(
        agent=agent,
        task=prompt,
        work_dir=project.work_dir,
        permission_mode=project.config.permission_mode,
    )

    review = _parse_review(result.output, record, hard_failures)
    review.contradictions = contradictions
    return review


def _parse_review(
    output: str, record: ExecutionRecord, hard_failures: List[str],
) -> ReviewResult:
    """Parse the review agent's output, incorporating hard signals."""
    json_match = re.search(r'```(?:json)?\s*\n(.*?)```', output, re.DOTALL)
    raw = json_match.group(1).strip() if json_match else output.strip()

    try:
        brace_start = raw.find('{')
        brace_end = raw.rfind('}')
        if brace_start >= 0 and brace_end > brace_start:
            raw = raw[brace_start:brace_end + 1]
        data = json.loads(raw)
    except json.JSONDecodeError:
        success = record.goals_met and not hard_failures
        return ReviewResult(
            success=success,
            result=TaskResult(
                success=success,
                summary="Execution completed" if success else "Execution failed",
                files_modified=record.final_state.get("files_modified", []),
                tests_passed=record.final_state.get("tests_passed"),
                issues_found=hard_failures,
                tokens_used=record.tokens_used,
                duration=record.duration,
            ),
            needs_replan=not success,
            feedback="; ".join(hard_failures) if hard_failures else "Could not parse review",
            failure_diagnosis="; ".join(hard_failures),
        )

    # Hard failures override LLM optimism
    llm_says_success = data.get("success", record.goals_met)
    actual_success = llm_says_success and not hard_failures

    task_result = TaskResult(
        success=actual_success,
        summary=data.get("summary", ""),
        files_modified=data.get("files_modified", []),
        tests_passed=data.get("tests_passed"),
        issues_found=data.get("issues_found", []) + hard_failures,
        tokens_used=record.tokens_used,
        duration=record.duration,
    )

    return ReviewResult(
        success=actual_success,
        result=task_result,
        needs_replan=data.get("needs_replan", False),
        feedback=data.get("replan_reason", ""),
        failure_diagnosis=data.get("failure_diagnosis", ""),
        facts_learned=data.get("facts_learned", []),
    )


# ─── Smart retry + auto-debug ───


def _compute_confidence(
    task: Task,
    record: ExecutionRecord,
    hard_signals: Dict[str, bool],
    contradictions: List[str],
    review_success: bool,
) -> float:
    """Compute confidence score (0.0 - 1.0) for a task result.

    Based on:
    - Hard signals pass rate
    - Contradiction count
    - Number of attempts
    - Goals met
    - Review assessment
    """
    score = 0.0
    weights_total = 0.0

    # 1. Hard signals (weight: 40%)
    if hard_signals:
        passed = sum(1 for v in hard_signals.values() if v)
        total = len(hard_signals)
        score += 0.4 * (passed / total)
        weights_total += 0.4
    else:
        # No automated checks = lower confidence
        score += 0.2
        weights_total += 0.4

    # 2. No contradictions (weight: 20%)
    if not contradictions:
        score += 0.2
    else:
        # Each contradiction reduces confidence
        penalty = min(len(contradictions) * 0.07, 0.2)
        score += 0.2 - penalty
    weights_total += 0.2

    # 3. Goals met (weight: 20%)
    if record.goals_met:
        score += 0.2
    weights_total += 0.2

    # 4. Review says success (weight: 10%)
    if review_success:
        score += 0.1
    weights_total += 0.1

    # 5. Attempt penalty (weight: 10%)
    attempt_score = max(0, 1.0 - (task.attempts - 1) * 0.3)
    score += 0.1 * attempt_score
    weights_total += 0.1

    # Normalize
    return round(min(1.0, score / weights_total * 1.0), 2) if weights_total > 0 else 0.0


def _prepare_retry(task: Task, review: ReviewResult):
    """Prepare a task for smart retry: add failure context."""
    diagnosis = review.failure_diagnosis or review.feedback or "Unknown failure"
    task.failure_reasons.append(diagnosis)
    task.status = "pending"


def _create_debug_task(project: Project, failed_task: Task) -> Task:
    """Create an analysis task after repeated failures.

    Instead of blindly retrying, this task asks Claude to analyze
    WHY previous attempts failed, producing actionable diagnosis.
    """
    task_id = project.next_task_id()

    failure_history = "\n".join(
        f"  Attempt {i+1}: {reason}"
        for i, reason in enumerate(failed_task.failure_reasons)
    )

    return Task(
        id=task_id,
        title=f"Debug: analyze why '{failed_task.title}' keeps failing",
        description=(
            f"The task '{failed_task.title}' has failed {failed_task.attempts} times.\n\n"
            f"Failure history:\n{failure_history}\n\n"
            "Your job:\n"
            "1. Read the code that was supposed to be modified\n"
            "2. Check test outputs and error messages\n"
            "3. Identify the ROOT CAUSE of repeated failure\n"
            "4. Propose a concrete fix strategy\n\n"
            "Report your findings in the shared state plan field."
        ),
        goal_type="debug",
        acceptance_criteria=["analysis produces actionable diagnosis"],
    )


# ─── Re-planning ───


REPLAN_PROMPT = """A task failed and needs re-planning.

PROJECT GOAL: {goal}

FAILED TASK: {task_title}
FAILURE DIAGNOSIS: {feedback}
ATTEMPT: {attempts}/{max_attempts}

COMPLETED TASKS SO FAR:
{completed}

REMAINING TASKS:
{remaining}

Create 1-3 new tasks to address the failure. Do NOT repeat already-completed work.
Each task MUST have concrete acceptance_criteria (behavioral where possible).

OUTPUT FORMAT (JSON only, no other text):
```json
[
  {{
    "title": "Short task title",
    "description": "What specifically to do",
    "acceptance_criteria": ["machine-checkable or behavioral criterion"],
    "depends_on": [],
    "goal_type": "fix|build|test"
  }}
]
```"""


def replan(
    project: Project,
    feedback: str,
    failed_task: Task,
) -> List[Task]:
    """Create new tasks after a failure."""
    agent = AgentDef(
        name="replanner",
        role="Create recovery tasks after a failure",
        mode="report",
        model=project.config.model,
        effort="medium",
        timeout=60,
    )

    completed = "\n".join(
        f"  - {t.title} ({'done' if t.status == 'done' else t.status})"
        for t in project.tasks if t.status == "done"
    ) or "  (none)"

    remaining = "\n".join(
        f"  - {t.title} ({t.status})"
        for t in project.tasks if t.status in ("pending", "failed")
    ) or "  (none)"

    prompt = REPLAN_PROMPT.format(
        goal=project.goal,
        task_title=failed_task.title,
        feedback=feedback,
        attempts=failed_task.attempts,
        max_attempts=failed_task.max_attempts,
        completed=completed,
        remaining=remaining,
    )

    result = run_agent(
        agent=agent,
        task=prompt,
        work_dir=project.work_dir,
        permission_mode=project.config.permission_mode,
    )

    if not result.success:
        return []

    new_tasks = _parse_tasks(result.output)
    base = len(project.tasks)
    for i, t in enumerate(new_tasks):
        t.id = f"task-{base + i + 1:03d}"

    return new_tasks


# ─── Execution record creation ───


def create_execution_record(
    task: Task,
    results: List[AgentResult],
    run_id: str = "",
    start_time: float = 0,
    snapshot_ref: str = "",
) -> ExecutionRecord:
    """Create an ExecutionRecord from adaptive run results."""
    duration = time.time() - start_time if start_time else 0

    final_state = {}
    agent_summaries = []
    total_tokens = 0
    for r in results:
        agent_summaries.append({
            "name": r.agent_name,
            "success": r.success,
            "output": r.output[:500] if r.output else "",
            "duration": r.duration,
        })
        from .state import extract_state_patch
        patch = extract_state_patch(r.output) if r.output else None
        if patch:
            final_state.update(patch)
        # Estimate tokens from output length (rough: 1 token ~ 4 chars)
        if r.output:
            total_tokens += len(r.output) // 4

    goals_met = final_state.get("done", False) or final_state.get("tests_passed", False)

    return ExecutionRecord(
        task_id=task.id,
        run_id=run_id or _generate_run_id(),
        started_at=datetime.now(timezone.utc).isoformat(),
        duration=duration,
        goals_met=goals_met,
        iterations=len(results),
        final_state=final_state,
        summary="",
        agent_results=agent_summaries,
        tokens_used=total_tokens,
        snapshot_ref=snapshot_ref,
    )


def _generate_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")


# ─── Context management ───


def _update_context(project: Project, task: Task, review: ReviewResult):
    """Update project context with structured info from completed task."""
    ctx = project.context

    if review.result.files_modified:
        touched = ctx.setdefault("files_touched", [])
        for f in review.result.files_modified:
            if f not in touched:
                touched.append(f)

    if review.facts_learned:
        facts = ctx.setdefault("facts", [])
        for fact in review.facts_learned:
            if fact not in facts:
                facts.append(fact)
        ctx["facts"] = ctx["facts"][-20:]

    if review.result.issues_found:
        issues = ctx.setdefault("open_issues", [])
        issues.extend(review.result.issues_found)
        ctx["open_issues"] = list(dict.fromkeys(ctx["open_issues"]))[-10:]

    if review.success and task.title:
        issues = ctx.get("open_issues", [])
        ctx["open_issues"] = [
            i for i in issues
            if i not in (review.result.issues_found or [])
        ]

    diff = _get_git_diff_summary(project.work_dir)
    if diff:
        ctx["last_diff_summary"] = diff


# ─── Strategic decisions ───


def _should_skip_task(project: Project, task: Task) -> Optional[str]:
    """Decide if a task should be skipped for strategic reasons.

    Returns skip reason, or None if task should proceed.
    """
    # 1. Over total budget
    if project.is_over_budget:
        return f"Project budget exhausted ({project.total_tokens:,} tokens used)"

    # 2. This task has been too expensive already
    if project.tokens_remaining > 0:
        remaining_tasks = sum(1 for t in project.tasks if t.status == "pending")
        if remaining_tasks > 0:
            fair_share = project.tokens_remaining / remaining_tasks
            # If this task already used 3x its fair share, skip
            task_tokens = sum(
                rec.tokens_used for rec in project.history
                if rec.task_id == task.id
            )
            if task_tokens > fair_share * 3 and task.attempts > 0:
                return (
                    f"Task consumed {task_tokens:,} tokens across {task.attempts} attempts "
                    f"(fair share: {fair_share:,.0f}). Skipping to preserve budget."
                )

    return None


def _should_downgrade_model(project: Project, task: Task) -> Optional[str]:
    """Suggest a cheaper model if budget is tight.

    Returns downgraded model name, or None.
    """
    if project.tokens_remaining <= 0:
        return None  # Unlimited budget

    remaining_tasks = sum(1 for t in project.tasks if t.status == "pending")
    if remaining_tasks == 0:
        return None

    fair_share = project.tokens_remaining / remaining_tasks
    avg_cost = project.cost_per_task_avg

    # If we're spending more than budget allows, suggest downgrade
    if avg_cost > 0 and fair_share < avg_cost * 0.7:
        current = project.config.model
        if current == "opus":
            return "sonnet"
        if current == "sonnet":
            return "haiku"

    return None


# ─── Main management loop ───


def run_project(
    project: Project,
    on_task_start: Optional[Callable[[Task], None]] = None,
    on_task_done: Optional[Callable[[Task, ReviewResult], None]] = None,
    on_info: Optional[Callable[[str], None]] = None,
    on_agent_start: Optional[Callable] = None,
    on_agent_done: Optional[Callable] = None,
) -> Project:
    """Management loop: decompose -> execute -> review -> repeat.

    Features:
    - Branch-per-task git isolation (merge on success, discard on failure)
    - Priority-based task selection (unblocking > critical > cheap)
    - Hard signal + contradiction detection review
    - Confidence scoring per task
    - Smart retry with failure diagnosis
    - Auto-debug: after max failures, creates analysis task
    - Cost tracking and strategic skip/downgrade
    - Adapter-type decided at decomposition (not guessed at runtime)
    """
    # Step 1: Decompose goal if no tasks yet
    if not project.tasks:
        tasks = []

        # Hybrid mode: explore first, then validate ideas into tasks
        if project.config.mode == "hybrid":
            if on_info:
                on_info("Exploring goal (hybrid mode)...")
            from .explorer import explore_goal, validate_and_convert_ideas
            ideas = explore_goal(
                project.goal,
                project.context,
                work_dir=project.work_dir,
                model=project.config.model,
                permission_mode=project.config.permission_mode,
            )
            if ideas and on_info:
                on_info(f"Explorer proposed {len(ideas)} ideas:")
                for idea in ideas:
                    on_info(f"  - {idea['title']}")

            if ideas:
                if on_info:
                    on_info("Validating and converting ideas into tasks...")
                tasks = validate_and_convert_ideas(
                    ideas,
                    project.goal,
                    work_dir=project.work_dir,
                    model=project.config.model,
                    permission_mode=project.config.permission_mode,
                )

            if not tasks and on_info:
                on_info("Explorer ideas did not produce valid tasks, falling back to normal decomposition...")

        # Default / fallback: normal decomposition
        if not tasks:
            if on_info:
                on_info("Decomposing goal into tasks...")
            tasks = decompose_goal(
                project.goal,
                project.work_dir,
                model=project.config.model,
                permission_mode=project.config.permission_mode,
            )

        project.tasks = tasks
        save_project(project)

        if on_info:
            on_info(f"Created {len(project.tasks)} tasks:")
            for t in project.tasks:
                deps = f" (after: {', '.join(t.depends_on)})" if t.depends_on else ""
                criteria = f" [{len(t.acceptance_criteria)} checks]" if t.acceptance_criteria else ""
                adapter_note = f" [{t.adapter_type}]" if t.adapter_type != "code" else ""
                on_info(f"  [{t.id}] {t.title}{deps}{criteria}{adapter_note}")

    # Determine main branch for branching
    main_branch = _get_main_branch(project.work_dir)

    # Step 2: Execute tasks
    tasks_executed = 0
    max_total = project.config.max_tasks

    while project.has_pending_tasks() and tasks_executed < max_total:
        if project.is_over_budget:
            if on_info:
                on_info(f"Project budget exhausted ({project.total_tokens:,} tokens). Stopping.")
            break

        task = select_next_task(project)
        if not task:
            if on_info:
                on_info("No executable tasks (dependencies not met or all exhausted)")
            break

        # Strategic: should we skip this task?
        skip_reason = _should_skip_task(project, task)
        if skip_reason:
            task.status = "failed"
            task.result = TaskResult(success=False, summary=f"Skipped: {skip_reason}")
            if on_info:
                on_info(f"SKIPPING {task.id}: {skip_reason}")
            save_project(project)
            continue

        # Strategic: should we downgrade the model?
        downgrade = _should_downgrade_model(project, task)
        if downgrade and on_info:
            on_info(f"Budget tight: downgrading model {project.config.model} -> {downgrade}")

        # Mark running
        task.status = "running"
        task.attempts += 1
        save_project(project)

        if on_task_start:
            on_task_start(task)
        if on_info:
            on_info(f"\n{'='*60}")
            retry_note = f" [RETRY: {'; '.join(task.failure_reasons[-1:])}]" if task.failure_reasons else ""
            budget_note = ""
            if project.tokens_remaining > 0:
                budget_note = f" [budget: {project.tokens_remaining:,} tokens left]"
            on_info(f"Task {task.id}: {task.title} (attempt {task.attempts}/{task.max_attempts}){retry_note}{budget_note}")
            on_info(f"{'='*60}")

        # Create task branch for isolation
        task_branch = ""
        if project.config.enable_snapshots:
            task_branch = _create_task_branch(project.work_dir, task.id, project.name)
            if task_branch and on_info:
                on_info(f"Working on branch: {task_branch}")

        # Build team and execute
        old_model = project.config.model
        if downgrade:
            project.config.model = downgrade
        team = build_team_for_task(task, project)
        project.config.model = old_model

        start_time = time.time()

        results = run_team_adaptive(
            team,
            on_agent_start=on_agent_start,
            on_agent_done=on_agent_done,
            on_info=on_info,
            permission_mode=project.config.permission_mode,
        )

        # Record execution
        record = create_execution_record(
            task, results, start_time=start_time, snapshot_ref=task_branch,
        )
        project.history.append(record)
        tasks_executed += 1

        # Update cumulative cost
        project.total_tokens += record.tokens_used
        project.total_duration += record.duration

        # Review execution
        if on_info:
            on_info(f"Reviewing task execution (~{record.tokens_used:,} tokens used)...")

        review = review_execution(task, record, project)

        # Compute confidence score
        hard_signals, _ = _check_hard_signals(task, record, project.work_dir)
        contradictions = _detect_contradictions(task, record, project.work_dir)
        task.confidence = _compute_confidence(
            task, record, hard_signals, contradictions, review.success,
        )

        # Log contradictions and confidence
        if review.contradictions and on_info:
            on_info("Contradictions detected:")
            for c in review.contradictions:
                on_info(f"  WARNING: {c}")
        if on_info:
            conf_color = "green" if task.confidence >= 0.8 else "yellow" if task.confidence >= 0.5 else "red"
            on_info(f"Confidence: [{conf_color}]{task.confidence:.0%}[/{conf_color}]")

        if review.success:
            task.status = "done"
            task.result = review.result
            _update_context(project, task, review)

            # Merge task branch into main
            if task_branch:
                merged = _merge_task_branch(project.work_dir, task_branch, main_branch)
                if merged and on_info:
                    on_info(f"Merged {task_branch} into {main_branch}")
                elif not merged and on_info:
                    on_info(f"WARNING: Could not merge {task_branch} (conflict?)")

            if on_info:
                on_info(f"Task {task.id} COMPLETED: {review.result.summary}")
        else:
            if task.attempts >= task.max_attempts:
                task.status = "failed"
                task.result = review.result
                if on_info:
                    on_info(
                        f"Task {task.id} FAILED (max attempts): "
                        f"{review.failure_diagnosis or review.result.summary}"
                    )

                # Auto-debug: create analysis task instead of giving up
                if task.goal_type != "debug":
                    debug_task = _create_debug_task(project, task)
                    project.tasks.append(debug_task)
                    if on_info:
                        on_info(
                            f"Auto-debug: created [{debug_task.id}] '{debug_task.title}' "
                            "to analyze failures before re-planning"
                        )

                # Discard task branch (selective rollback — only this task's changes)
                if task_branch:
                    rollback_reason = _check_rollback_needed(task, review, project)
                    if rollback_reason:
                        _discard_task_branch(project.work_dir, task_branch, main_branch)
                        if on_info:
                            on_info(f"Discarded branch {task_branch}: {rollback_reason}")
                    else:
                        # Task failed but didn't break things — merge partial progress
                        _merge_task_branch(project.work_dir, task_branch, main_branch)
                        if on_info:
                            on_info(f"Kept partial progress from {task_branch}")
            else:
                # Smart retry — discard branch, will retry clean
                if task_branch:
                    _discard_task_branch(project.work_dir, task_branch, main_branch)
                _prepare_retry(task, review)
                if on_info:
                    on_info(f"Task {task.id} will retry: {review.failure_diagnosis or 'issues found'}")

        if on_task_done:
            on_task_done(task, review)

        # Re-plan if needed
        if review.needs_replan and review.feedback:
            if on_info:
                on_info(f"Re-planning due to: {review.feedback}")
            new_tasks = replan(project, review.feedback, task)
            if new_tasks:
                project.tasks.extend(new_tasks)
                if on_info:
                    on_info(f"Added {len(new_tasks)} new tasks:")
                    for nt in new_tasks:
                        on_info(f"  [{nt.id}] {nt.title}")

        # ─── Closed-loop feedback: generate follow-ups from results ───
        if project.config.mode == "hybrid" and task.result:
            from .explorer import generate_followup_tasks
            followups = generate_followup_tasks(
                task, project,
                work_dir=project.work_dir,
                model=project.config.model,
                permission_mode=project.config.permission_mode,
            )
            if followups:
                for ft in followups:
                    ft.id = project.next_task_id()
                    project.tasks.append(ft)
                if on_info:
                    on_info(f"Feedback loop: {len(followups)} follow-up tasks generated:")
                    for ft in followups:
                        on_info(f"  [{ft.id}] {ft.title}")

        save_project(project)

    # Final status
    if project.all_tasks_done():
        project.status = "completed"
    elif not project.has_pending_tasks():
        project.status = "failed"
    else:
        project.status = "paused"

    save_project(project)

    # Final cost summary
    if on_info:
        on_info(f"\nProject cost: ~{project.total_tokens:,} tokens, {project.total_duration:.1f}s")
        avg_conf = sum(t.confidence for t in project.tasks if t.confidence > 0)
        conf_count = sum(1 for t in project.tasks if t.confidence > 0)
        if conf_count:
            on_info(f"Average confidence: {avg_conf/conf_count:.0%}")

    return project


def _check_rollback_needed(task: Task, review: ReviewResult, project: Project) -> str:
    """Determine if we should discard a task branch after failure.

    Returns reason string if discard needed, empty string to keep partial progress.
    """
    if task.goal_type != "test":
        issues = review.result.issues_found or []
        for issue in issues:
            lower = issue.lower()
            if any(kw in lower for kw in ["broke", "regression", "import error", "syntax error"]):
                return f"Task may have caused regression: {issue[:80]}"

    for contradiction in review.contradictions:
        if "agent(s) failed but state reports done" in contradiction:
            return "Inconsistent state suggests damage"

    return ""
