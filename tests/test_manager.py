"""Tests for the management layer logic (no LLM calls)."""

import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from agent_lab.project import Project, ProjectConfig, Task, TaskResult, ExecutionRecord
from agent_lab.manager import (
    select_next_task,
    build_team_for_task,
    _parse_tasks,
    _criterion_to_command,
    _check_hard_signals,
    _build_goals,
    _build_workers,
    _update_context,
    _prepare_retry,
    _detect_contradictions,
    _should_skip_task,
    _should_downgrade_model,
    _create_debug_task,
    _check_rollback_needed,
    _compute_confidence,
    ReviewResult,
)


# ─── Task parsing ───


def test_parse_tasks_json():
    output = '''```json
[
  {
    "title": "Fix tests",
    "description": "Run pytest and fix failures",
    "acceptance_criteria": ["pytest passes"],
    "files_expected": ["tests/test_main.py"],
    "depends_on": [],
    "goal_type": "fix"
  },
  {
    "title": "Add validation",
    "description": "Add input validation",
    "acceptance_criteria": ["endpoint returns 400 on invalid input"],
    "depends_on": ["task-001"],
    "goal_type": "build"
  }
]
```'''
    tasks = _parse_tasks(output)
    assert len(tasks) == 2
    assert tasks[0].id == "task-001"
    assert tasks[0].title == "Fix tests"
    assert tasks[0].goal_type == "fix"
    assert tasks[0].acceptance_criteria == ["pytest passes"]
    assert tasks[0].files_expected == ["tests/test_main.py"]
    assert tasks[1].depends_on == ["task-001"]


def test_parse_tasks_fallback():
    tasks = _parse_tasks("this is not json at all")
    assert len(tasks) == 1
    assert tasks[0].id == "task-001"


def test_parse_tasks_empty_array():
    tasks = _parse_tasks("```json\n[]\n```")
    assert len(tasks) == 1  # Fallback to single task


def test_parse_tasks_ensures_acceptance_criteria():
    output = '''```json
[{"title": "Do stuff", "description": "Do it"}]
```'''
    tasks = _parse_tasks(output)
    assert len(tasks[0].acceptance_criteria) > 0


# ─── Task selection ───


def test_select_next_task_simple():
    p = Project(name="test", goal="test")
    p.tasks = [
        Task(id="task-001", title="T1", description="D1"),
        Task(id="task-002", title="T2", description="D2", depends_on=["task-001"]),
    ]
    task = select_next_task(p)
    assert task.id == "task-001"


def test_select_next_task_with_deps_met():
    p = Project(name="test", goal="test")
    p.tasks = [
        Task(id="task-001", title="T1", description="D1", status="done"),
        Task(id="task-002", title="T2", description="D2", depends_on=["task-001"]),
    ]
    task = select_next_task(p)
    assert task.id == "task-002"


def test_select_next_task_none_available():
    p = Project(name="test", goal="test")
    p.tasks = [
        Task(id="task-001", title="T1", description="D1", status="pending"),
        Task(id="task-002", title="T2", description="D2", depends_on=["task-001"]),
    ]
    p.tasks[0].attempts = 2
    p.tasks[0].max_attempts = 2
    task = select_next_task(p)
    assert task is None


def test_select_next_task_priority_order():
    p = Project(name="test", goal="test")
    p.tasks = [
        Task(id="task-001", title="Build", description="D1", goal_type="build"),
        Task(id="task-002", title="Fix", description="D2", goal_type="fix"),
        Task(id="task-003", title="Blocked", description="D3", depends_on=["task-001", "task-002"]),
    ]
    task = select_next_task(p)
    assert task.id == "task-002"  # Higher priority (fix + blocks)


# ─── Criterion to command ───


def test_criterion_to_command_pytest():
    assert _criterion_to_command("pytest tests/") == "pytest tests/"
    assert _criterion_to_command("pytest tests/test_api.py passes") == "pytest tests/test_api.py"


def test_criterion_to_command_python():
    assert _criterion_to_command("python -m mymodule") == "python -m mymodule"


def test_criterion_to_command_file_exists():
    assert _criterion_to_command("file src/auth.py exists") == "test -f src/auth.py"


def test_criterion_to_command_unknown():
    assert _criterion_to_command("code is clean") is None
    assert _criterion_to_command("everything works") is None


def test_criterion_to_command_behavioral():
    """Behavioral criteria should NOT be converted to commands."""
    assert _criterion_to_command("POST /users with invalid email returns 400") is None
    assert _criterion_to_command("rate limiter blocks after 100 requests") is None


# ─── Hard signals ───


def test_check_hard_signals_file_exists():
    with tempfile.TemporaryDirectory() as tmpdir:
        (Path(tmpdir) / "src").mkdir()
        (Path(tmpdir) / "src" / "main.py").write_text("# code")

        task = Task(
            id="task-001", title="Test", description="D",
            files_expected=["src/main.py", "src/missing.py"],
        )
        record = ExecutionRecord(
            task_id="task-001", run_id="test", started_at="now",
            duration=1, goals_met=True, iterations=1,
            final_state={"files_modified": ["src/main.py"]},
        )

        signals, failures = _check_hard_signals(task, record, tmpdir)
        assert signals["file:src/main.py"] is True
        assert signals["file:src/missing.py"] is False
        assert any("missing" in f for f in failures)


def test_check_hard_signals_state():
    task = Task(id="task-001", title="Test", description="D", goal_type="build")
    record = ExecutionRecord(
        task_id="task-001", run_id="test", started_at="now",
        duration=1, goals_met=True, iterations=1,
        final_state={"tests_passed": False, "files_modified": ["a.py"]},
    )

    signals, failures = _check_hard_signals(task, record, ".")
    assert signals["tests_passed"] is False
    assert any("Tests" in f for f in failures)


def test_check_hard_signals_no_changes():
    """Only checks files_modified when files_expected is set."""
    task = Task(id="task-001", title="Test", description="D", goal_type="fix",
                files_expected=["src/fix.py"])
    record = ExecutionRecord(
        task_id="task-001", run_id="test", started_at="now",
        duration=1, goals_met=True, iterations=1,
        final_state={"files_modified": []},
    )

    signals, failures = _check_hard_signals(task, record, ".")
    assert signals["has_changes"] is False
    assert any("No files" in f for f in failures)


def test_check_hard_signals_no_files_expected():
    """Without files_expected, no 'has_changes' check."""
    task = Task(id="task-001", title="Research", description="D", goal_type="build")
    record = ExecutionRecord(
        task_id="task-001", run_id="test", started_at="now",
        duration=1, goals_met=True, iterations=1,
        final_state={"files_modified": []},
    )

    signals, failures = _check_hard_signals(task, record, ".")
    assert "has_changes" not in signals


# ─── Contradiction detection ───


def test_detect_contradictions_code_without_tests():
    task = Task(id="t", title="T", description="D", goal_type="build")
    record = ExecutionRecord(
        task_id="t", run_id="r", started_at="now",
        duration=30, goals_met=True, iterations=2,
        final_state={
            "files_modified": ["src/a.py", "src/b.py", "src/c.py"],
            "done": True,
        },
    )
    warnings = _detect_contradictions(task, record, ".")
    assert len(warnings) >= 1
    assert any("no test files" in w.lower() for w in warnings)


def test_detect_contradictions_fix_without_code_change():
    task = Task(id="t", title="T", description="D", goal_type="fix")
    record = ExecutionRecord(
        task_id="t", run_id="r", started_at="now",
        duration=30, goals_met=True, iterations=2,
        final_state={
            "files_modified": [],
            "tests_passed": True,
        },
    )
    warnings = _detect_contradictions(task, record, ".")
    assert any("fix" in w.lower() and "no source code" in w.lower() for w in warnings)


def test_detect_contradictions_fast_build():
    task = Task(id="t", title="T", description="D", goal_type="build")
    record = ExecutionRecord(
        task_id="t", run_id="r", started_at="now",
        duration=5, goals_met=True, iterations=1,
        final_state={"files_modified": [], "done": True},
    )
    warnings = _detect_contradictions(task, record, ".")
    assert any("fast" in w.lower() or "5.0s" in w for w in warnings)


def test_detect_contradictions_failed_agents_but_done():
    task = Task(id="t", title="T", description="D")
    record = ExecutionRecord(
        task_id="t", run_id="r", started_at="now",
        duration=30, goals_met=True, iterations=2,
        final_state={"done": True},
        agent_results=[
            {"name": "dev", "success": False, "output": "error"},
        ],
    )
    warnings = _detect_contradictions(task, record, ".")
    assert any("agent(s) failed" in w.lower() for w in warnings)


def test_detect_contradictions_many_issues_but_done():
    task = Task(id="t", title="T", description="D")
    record = ExecutionRecord(
        task_id="t", run_id="r", started_at="now",
        duration=30, goals_met=True, iterations=2,
        final_state={"done": True, "issues": ["a", "b", "c"]},
    )
    warnings = _detect_contradictions(task, record, ".")
    assert any("issues" in w.lower() for w in warnings)


def test_no_contradictions_clean_run():
    task = Task(id="t", title="T", description="D", goal_type="build")
    record = ExecutionRecord(
        task_id="t", run_id="r", started_at="now",
        duration=60, goals_met=True, iterations=3,
        final_state={
            "files_modified": ["src/api.py", "tests/test_api.py"],
            "done": True,
            "issues": [],
        },
        agent_results=[
            {"name": "dev", "success": True, "output": "done"},
        ],
    )
    warnings = _detect_contradictions(task, record, ".")
    assert len(warnings) == 0


# ─── Strategic decisions ───


def test_should_skip_task_over_budget():
    p = Project(
        name="test", goal="test",
        config=ProjectConfig(budget_tokens_total=1000),
        total_tokens=1500,
    )
    task = Task(id="t", title="T", description="D")
    reason = _should_skip_task(p, task)
    assert reason is not None
    assert "exhausted" in reason


def test_should_skip_task_expensive_retry():
    p = Project(
        name="test", goal="test",
        config=ProjectConfig(budget_tokens_total=10000),
        total_tokens=8000,  # only 2000 left
    )
    p.tasks = [
        Task(id="task-001", title="T", description="D", attempts=1),
        Task(id="task-002", title="T2", description="D2"),
    ]
    # task-001 already used 8000 tokens — way more than fair share (1000 per task)
    p.history = [
        ExecutionRecord(
            task_id="task-001", run_id="r", started_at="now",
            duration=60, goals_met=False, iterations=3,
            tokens_used=8000,
        ),
    ]
    reason = _should_skip_task(p, p.tasks[0])
    assert reason is not None
    assert "consumed" in reason


def test_should_not_skip_within_budget():
    p = Project(
        name="test", goal="test",
        config=ProjectConfig(budget_tokens_total=100000),
        total_tokens=1000,
    )
    p.tasks = [Task(id="t", title="T", description="D")]
    reason = _should_skip_task(p, p.tasks[0])
    assert reason is None


def test_should_downgrade_model():
    p = Project(
        name="test", goal="test",
        config=ProjectConfig(model="opus", budget_tokens_total=10000),
        total_tokens=8000,
    )
    p.tasks = [
        Task(id="t1", title="T1", description="D", status="done",
             result=TaskResult(success=True, summary="OK", tokens_used=4000)),
        Task(id="t2", title="T2", description="D"),
    ]
    downgrade = _should_downgrade_model(p, p.tasks[1])
    assert downgrade == "sonnet"


def test_should_not_downgrade_unlimited():
    p = Project(name="test", goal="test", config=ProjectConfig(model="opus"))
    task = Task(id="t", title="T", description="D")
    assert _should_downgrade_model(p, task) is None


# ─── Auto-debug ───


def test_create_debug_task():
    p = Project(name="test", goal="test")
    p.tasks = [
        Task(id="task-001", title="Fix API", description="D",
             failure_reasons=["import error", "timeout"]),
    ]
    debug = _create_debug_task(p, p.tasks[0])
    assert debug.goal_type == "debug"
    assert "Fix API" in debug.title
    assert "import error" in debug.description
    assert "timeout" in debug.description


def test_build_workers_debug():
    workers = _build_workers(
        Task(id="t", title="T", description="D", goal_type="debug"), "sonnet"
    )
    assert len(workers) == 1
    assert workers[0].name == "debugger"
    assert workers[0].mode == "report"  # Read-only


def test_build_goals_debug():
    goals = _build_goals(Task(id="t", title="T", description="D", goal_type="debug"))
    assert goals == [{"type": "state_not_empty", "key": "plan"}]


# ─── Rollback detection ───


def test_check_rollback_regression():
    task = Task(id="t", title="T", description="D", goal_type="build")
    review = ReviewResult(
        success=False,
        result=TaskResult(
            success=False, summary="Broke things",
            issues_found=["Broke existing auth tests"],
        ),
        needs_replan=False,
        feedback="",
        contradictions=[],
    )
    p = Project(name="test", goal="test")
    reason = _check_rollback_needed(task, review, p)
    assert "regression" in reason.lower()


def test_check_rollback_inconsistent_state():
    task = Task(id="t", title="T", description="D")
    review = ReviewResult(
        success=False,
        result=TaskResult(success=False, summary="Failed"),
        needs_replan=False,
        feedback="",
        contradictions=["1 agent(s) failed but state reports done=true"],
    )
    p = Project(name="test", goal="test")
    reason = _check_rollback_needed(task, review, p)
    assert "damage" in reason.lower()


def test_check_rollback_not_needed():
    task = Task(id="t", title="T", description="D")
    review = ReviewResult(
        success=False,
        result=TaskResult(
            success=False, summary="Didn't finish",
            issues_found=["needs more work"],
        ),
        needs_replan=False,
        feedback="",
        contradictions=[],
    )
    p = Project(name="test", goal="test")
    reason = _check_rollback_needed(task, review, p)
    assert reason == ""


# ─── Team building ───


def test_build_team_for_task_simple():
    """Simple fix task should use pipeline (fast path)."""
    p = Project(name="test", goal="Fix bugs", config=ProjectConfig(model="haiku"))
    p.tasks = [
        Task(id="task-001", title="Fix tests", description="Run pytest",
             acceptance_criteria=["pytest tests/ passes"],
             goal_type="fix"),
    ]

    team = build_team_for_task(p.tasks[0], p)
    assert team.strategy == "pipeline"
    assert "Fix tests" in team.task
    assert any(a.name == "developer" for a in team.agents)
    # No controller in simple mode
    assert not any(a.name == "controller" for a in team.agents)


def test_build_team_for_task_complex():
    """Complex build task with many criteria should use adaptive."""
    p = Project(name="test", goal="Build API", config=ProjectConfig(model="haiku"))
    p.tasks = [
        Task(id="task-001", title="Build API", description="Full API",
             acceptance_criteria=["pytest passes", "endpoint returns 200",
                                  "POST /users returns 201", "validation works"],
             goal_type="build"),
    ]

    team = build_team_for_task(p.tasks[0], p)
    assert team.strategy == "adaptive"
    assert any(a.name == "controller" for a in team.agents)


def test_build_team_behavioral_criteria():
    """Behavioral criteria should appear as BEHAVIORAL REQUIREMENTS."""
    p = Project(name="test", goal="Add validation")
    p.tasks = [
        Task(id="task-001", title="Validate input", description="Add validation logic",
             acceptance_criteria=[
                 "pytest tests/ passes",
                 "invalid input is rejected with error message",
                 "empty name field causes validation failure",
             ]),
    ]

    team = build_team_for_task(p.tasks[0], p)
    assert "BEHAVIORAL REQUIREMENTS" in team.task
    assert "invalid input is rejected" in team.task
    # pytest should be under automated checks
    assert "ACCEPTANCE CRITERIA (automated checks" in team.task


def test_build_team_with_retry_context():
    p = Project(name="test", goal="Fix bugs")
    task = Task(
        id="task-001", title="Fix", description="Fix it",
        failure_reasons=["import error in test_api.py"],
    )
    p.tasks = [task]

    team = build_team_for_task(task, p)
    assert "PREVIOUS ATTEMPT FAILED" in team.task
    assert "import error" in team.task


def test_build_team_with_project_context():
    p = Project(name="test", goal="Improve API")
    p.context = {
        "facts": ["Uses FastAPI", "DB is PostgreSQL"],
        "open_issues": ["no rate limiting"],
        "files_touched": ["src/api.py"],
        "last_diff_summary": "",
    }
    p.tasks = [
        Task(id="task-001", title="Done", description="D", status="done",
             result=TaskResult(success=True, summary="Fixed auth")),
        Task(id="task-002", title="Current", description="Do this",
             depends_on=["task-001"]),
    ]

    team = build_team_for_task(p.tasks[1], p)
    assert "Uses FastAPI" in team.task
    assert "no rate limiting" in team.task
    assert "Done: Fixed auth" in team.task


# ─── Goals ───


def test_build_goals_fix():
    goals = _build_goals(Task(id="t", title="T", description="D", goal_type="fix"))
    assert goals == [{"type": "state_equals", "key": "done", "value": True}]


def test_build_goals_test():
    goals = _build_goals(Task(id="t", title="T", description="D", goal_type="test"))
    assert goals == [{"type": "state_equals", "key": "tests_passed", "value": True}]


# ─── Workers ───


def test_build_workers_fix():
    workers = _build_workers(Task(id="t", title="T", description="D", goal_type="fix"), "sonnet")
    assert len(workers) == 1
    assert workers[0].name == "developer"


def test_build_workers_build():
    workers = _build_workers(Task(id="t", title="T", description="D", goal_type="build"), "sonnet")
    assert len(workers) == 2
    names = {w.name for w in workers}
    assert "developer" in names
    assert "tester" in names


# ─── Context management ───


def test_update_context():
    p = Project(name="test", goal="test", context={
        "facts": [],
        "open_issues": ["old issue"],
        "files_touched": [],
        "last_diff_summary": "",
    })
    task = Task(id="task-001", title="T", description="D")
    review = ReviewResult(
        success=True,
        result=TaskResult(
            success=True, summary="Done",
            files_modified=["a.py", "b.py"],
            issues_found=["old issue"],
        ),
        needs_replan=False,
        feedback="",
        facts_learned=["uses JWT tokens"],
    )

    _update_context(p, task, review)

    assert "a.py" in p.context["files_touched"]
    assert "b.py" in p.context["files_touched"]
    assert "uses JWT tokens" in p.context["facts"]
    assert "old issue" not in p.context["open_issues"]


def test_update_context_caps_facts():
    p = Project(name="test", goal="test", context={
        "facts": [f"fact-{i}" for i in range(25)],
        "open_issues": [],
        "files_touched": [],
        "last_diff_summary": "",
    })
    task = Task(id="task-001", title="T", description="D")
    review = ReviewResult(
        success=True,
        result=TaskResult(success=True, summary="Done"),
        needs_replan=False,
        feedback="",
        facts_learned=["new fact"],
    )

    _update_context(p, task, review)
    assert len(p.context["facts"]) <= 20


# ─── Smart retry ───


def test_prepare_retry():
    task = Task(id="task-001", title="T", description="D", status="running")
    review = ReviewResult(
        success=False,
        result=TaskResult(success=False, summary="Failed"),
        needs_replan=False,
        feedback="test feedback",
        failure_diagnosis="import error in module X",
    )

    _prepare_retry(task, review)

    assert task.status == "pending"
    assert "import error in module X" in task.failure_reasons


# ─── Cost tracking ───


def test_project_budget_unlimited():
    p = Project(name="test", goal="test")
    assert p.is_over_budget is False
    assert p.tokens_remaining == -1


def test_project_budget_tracking():
    p = Project(
        name="test", goal="test",
        config=ProjectConfig(budget_tokens_total=50000),
        total_tokens=30000,
    )
    assert p.is_over_budget is False
    assert p.tokens_remaining == 20000

    p.total_tokens = 60000
    assert p.is_over_budget is True
    assert p.tokens_remaining == 0


def test_project_cost_per_task_avg():
    p = Project(name="test", goal="test")
    p.tasks = [
        Task(id="t1", title="T1", description="D", status="done",
             result=TaskResult(success=True, summary="OK", tokens_used=1000)),
        Task(id="t2", title="T2", description="D", status="done",
             result=TaskResult(success=True, summary="OK", tokens_used=3000)),
        Task(id="t3", title="T3", description="D"),
    ]
    assert p.cost_per_task_avg == 2000.0


# ─── Confidence score ───


def test_confidence_perfect():
    """All signals pass, goals met, first attempt, no contradictions."""
    task = Task(id="t", title="T", description="D", attempts=1)
    record = ExecutionRecord(
        task_id="t", run_id="r", started_at="now",
        duration=30, goals_met=True, iterations=2,
    )
    signals = {"tests_passed": True, "has_changes": True}
    score = _compute_confidence(task, record, signals, [], True)
    assert score >= 0.9


def test_confidence_some_failures():
    """Half signals pass, goals met, first attempt."""
    task = Task(id="t", title="T", description="D", attempts=1)
    record = ExecutionRecord(
        task_id="t", run_id="r", started_at="now",
        duration=30, goals_met=True, iterations=2,
    )
    signals = {"tests_passed": True, "has_changes": False}
    score = _compute_confidence(task, record, signals, [], True)
    assert 0.5 < score < 0.9


def test_confidence_with_contradictions():
    """Good signals but contradictions reduce confidence."""
    task = Task(id="t", title="T", description="D", attempts=1)
    record = ExecutionRecord(
        task_id="t", run_id="r", started_at="now",
        duration=30, goals_met=True, iterations=2,
    )
    signals = {"tests_passed": True}
    contradictions = ["code changed but no tests", "suspiciously fast"]
    score = _compute_confidence(task, record, signals, contradictions, True)
    assert score < 0.9  # Contradictions reduce it


def test_confidence_retry_penalty():
    """Multiple attempts reduce confidence."""
    task = Task(id="t", title="T", description="D", attempts=3)
    record = ExecutionRecord(
        task_id="t", run_id="r", started_at="now",
        duration=30, goals_met=True, iterations=2,
    )
    signals = {"tests_passed": True}
    score = _compute_confidence(task, record, signals, [], True)
    assert score < 0.95  # Attempt penalty


def test_confidence_no_signals():
    """No automated checks = lower confidence."""
    task = Task(id="t", title="T", description="D", attempts=1)
    record = ExecutionRecord(
        task_id="t", run_id="r", started_at="now",
        duration=30, goals_met=True, iterations=2,
    )
    score = _compute_confidence(task, record, {}, [], True)
    assert score < 0.9  # No signals = less certain


def test_confidence_total_failure():
    """Nothing works."""
    task = Task(id="t", title="T", description="D", attempts=2)
    record = ExecutionRecord(
        task_id="t", run_id="r", started_at="now",
        duration=30, goals_met=False, iterations=2,
    )
    signals = {"tests_passed": False, "has_changes": False}
    score = _compute_confidence(task, record, signals, ["suspicious"], False)
    assert score < 0.3


# ─── adapter_type in decomposition ───


def test_parse_tasks_adapter_type():
    output = '''```json
[
  {"title": "Add endpoint", "description": "Create API", "adapter_type": "web", "goal_type": "build"},
  {"title": "Write docs", "description": "Documentation", "adapter_type": "content"}
]
```'''
    tasks = _parse_tasks(output)
    assert tasks[0].adapter_type == "web"
    assert tasks[1].adapter_type == "content"


def test_parse_tasks_adapter_type_default():
    """Missing adapter_type defaults to 'code'."""
    output = '''```json
[{"title": "Fix bug", "description": "Fix it"}]
```'''
    tasks = _parse_tasks(output)
    assert tasks[0].adapter_type == "code"


def test_parse_tasks_adapter_type_invalid():
    """Invalid adapter_type defaults to 'code'."""
    output = '''```json
[{"title": "Do stuff", "description": "D", "adapter_type": "magic"}]
```'''
    tasks = _parse_tasks(output)
    assert tasks[0].adapter_type == "code"
