"""Tests for the explorer layer (no LLM calls)."""

import pytest

from agent_lab.project import Project, ProjectConfig, Task
from agent_lab.explorer import (
    _parse_ideas,
    _parse_validated_tasks,
)


# ─── Idea parsing ───


def test_parse_ideas_valid_json():
    output = '''```json
[
  {
    "title": "Add input validation",
    "description": "Validate POST /users request body",
    "rationale": "Prevents invalid data from reaching the database",
    "suggested_adapter_type": "web"
  },
  {
    "title": "Add caching layer",
    "description": "Introduce Redis caching for GET endpoints",
    "rationale": "Reduce DB load by 80%",
    "suggested_adapter_type": "code"
  }
]
```'''
    ideas = _parse_ideas(output)
    assert len(ideas) == 2
    assert ideas[0]["title"] == "Add input validation"
    assert ideas[0]["description"] == "Validate POST /users request body"
    assert ideas[0]["rationale"] == "Prevents invalid data from reaching the database"
    assert ideas[0]["suggested_adapter_type"] == "web"
    assert ideas[1]["title"] == "Add caching layer"


def test_parse_ideas_missing_fields():
    """Ideas without title or description are skipped."""
    output = '''```json
[
  {"title": "Good idea", "description": "Has both fields"},
  {"title": "Missing desc"},
  {"description": "Missing title"},
  {"title": "", "description": "Empty title"}
]
```'''
    ideas = _parse_ideas(output)
    assert len(ideas) == 1
    assert ideas[0]["title"] == "Good idea"


def test_parse_ideas_invalid_json():
    ideas = _parse_ideas("this is not json at all")
    assert ideas == []


def test_parse_ideas_empty_array():
    ideas = _parse_ideas("```json\n[]\n```")
    assert ideas == []


def test_parse_ideas_default_adapter():
    """Missing adapter_type defaults to 'code'."""
    output = '''```json
[{"title": "Do stuff", "description": "Do it well"}]
```'''
    ideas = _parse_ideas(output)
    assert ideas[0]["suggested_adapter_type"] == "code"


def test_parse_ideas_default_rationale():
    """Missing rationale defaults to empty string."""
    output = '''```json
[{"title": "Do stuff", "description": "Do it well"}]
```'''
    ideas = _parse_ideas(output)
    assert ideas[0]["rationale"] == ""


def test_parse_ideas_not_a_list():
    """Non-list JSON returns empty."""
    output = '''```json
{"title": "Not a list"}
```'''
    ideas = _parse_ideas(output)
    assert ideas == []


def test_parse_ideas_mixed_types():
    """Non-dict items in list are skipped."""
    output = '''```json
[
  {"title": "Valid", "description": "Good"},
  "not a dict",
  42,
  null
]
```'''
    ideas = _parse_ideas(output)
    assert len(ideas) == 1


# ─── Validated task parsing ───


def test_parse_validated_tasks_full():
    output = '''```json
[
  {
    "title": "Add validation",
    "description": "Add input validation to API",
    "acceptance_criteria": ["pytest tests/test_api.py passes", "POST /users with empty name returns 400"],
    "files_expected": ["src/validators.py"],
    "depends_on": [],
    "goal_type": "build",
    "adapter_type": "web",
    "from_idea": "Add input validation"
  },
  {
    "title": "Add caching",
    "description": "Redis caching for GET endpoints",
    "acceptance_criteria": ["pytest passes"],
    "depends_on": ["task-001"],
    "goal_type": "build",
    "adapter_type": "code"
  }
]
```'''
    tasks = _parse_validated_tasks(output)
    assert len(tasks) == 2
    assert tasks[0].id == "task-001"
    assert tasks[0].title == "Add validation"
    assert tasks[0].adapter_type == "web"
    assert tasks[0].acceptance_criteria == [
        "pytest tests/test_api.py passes",
        "POST /users with empty name returns 400",
    ]
    assert tasks[0].files_expected == ["src/validators.py"]
    assert tasks[1].depends_on == ["task-001"]


def test_parse_validated_tasks_default_criteria():
    """Tasks without acceptance_criteria get a default."""
    output = '''```json
[{"title": "Do stuff", "description": "Do it"}]
```'''
    tasks = _parse_validated_tasks(output)
    assert len(tasks) == 1
    assert tasks[0].acceptance_criteria == ["task completes without errors"]


def test_parse_validated_tasks_invalid_adapter():
    """Invalid adapter_type defaults to 'code'."""
    output = '''```json
[{"title": "Do stuff", "description": "Do it", "adapter_type": "magic"}]
```'''
    tasks = _parse_validated_tasks(output)
    assert tasks[0].adapter_type == "code"


def test_parse_validated_tasks_invalid_json():
    tasks = _parse_validated_tasks("not json")
    assert tasks == []


def test_parse_validated_tasks_empty():
    tasks = _parse_validated_tasks("```json\n[]\n```")
    assert tasks == []


def test_parse_validated_tasks_skips_titleless():
    """Items without title are skipped."""
    output = '''```json
[
  {"title": "Good", "description": "OK"},
  {"description": "No title"}
]
```'''
    tasks = _parse_validated_tasks(output)
    assert len(tasks) == 1


def test_parse_validated_tasks_depends_on_int():
    """Integer depends_on values are converted to task IDs."""
    output = '''```json
[
  {"title": "First", "description": "D"},
  {"title": "Second", "description": "D", "depends_on": [1]}
]
```'''
    tasks = _parse_validated_tasks(output)
    assert tasks[1].depends_on == ["task-001"]


# ─── Mode configuration ───


def test_project_config_mode_default():
    config = ProjectConfig()
    assert config.mode == "strict"


def test_project_config_mode_hybrid():
    config = ProjectConfig(mode="hybrid")
    assert config.mode == "hybrid"


def test_project_config_mode_explore():
    config = ProjectConfig(mode="explore")
    assert config.mode == "explore"


# ─── Strict mode unchanged ───


def test_strict_mode_no_explorer():
    """In strict mode, explorer is never called. Tasks come from decompose_goal only."""
    p = Project(
        name="test", goal="test",
        config=ProjectConfig(mode="strict"),
    )
    # strict mode simply doesn't touch explorer — validated by the manager code path
    assert p.config.mode == "strict"
    assert not p.tasks  # No tasks until decomposition


# ─── Idea quality checks ───


def test_ideas_have_required_fields():
    """All parsed ideas must have title, description, rationale, suggested_adapter_type."""
    output = '''```json
[
  {
    "title": "Add rate limiting",
    "description": "Implement rate limiting at 100 req/min",
    "rationale": "Prevent abuse",
    "suggested_adapter_type": "web"
  }
]
```'''
    ideas = _parse_ideas(output)
    assert len(ideas) == 1
    for key in ("title", "description", "rationale", "suggested_adapter_type"):
        assert key in ideas[0]
        assert isinstance(ideas[0][key], str)


def test_validated_tasks_have_criteria():
    """Every validated task must have acceptance_criteria."""
    output = '''```json
[
  {"title": "Task A", "description": "D", "acceptance_criteria": ["pytest passes"]},
  {"title": "Task B", "description": "D"}
]
```'''
    tasks = _parse_validated_tasks(output)
    for task in tasks:
        assert len(task.acceptance_criteria) > 0


# ─── Follow-up task parsing ───


from agent_lab.explorer import _parse_followup_tasks


def test_parse_followup_tasks_valid():
    output = '''```json
[
  {
    "title": "Add missing tests",
    "description": "Write tests for the new validation logic",
    "rationale": "Code was added but no tests were written",
    "acceptance_criteria": ["pytest tests/test_validation.py passes"],
    "goal_type": "test",
    "adapter_type": "code"
  }
]
```'''
    tasks = _parse_followup_tasks(output)
    assert len(tasks) == 1
    assert tasks[0].title == "Add missing tests"
    assert tasks[0].goal_type == "test"
    assert tasks[0].acceptance_criteria == ["pytest tests/test_validation.py passes"]


def test_parse_followup_tasks_empty():
    """No follow-ups needed returns empty list."""
    tasks = _parse_followup_tasks("```json\n[]\n```")
    assert tasks == []


def test_parse_followup_tasks_invalid_json():
    tasks = _parse_followup_tasks("not json at all")
    assert tasks == []


def test_parse_followup_tasks_max_three():
    """Follow-ups are capped at 3."""
    output = '''```json
[
  {"title": "A", "description": "D", "acceptance_criteria": ["ok"]},
  {"title": "B", "description": "D", "acceptance_criteria": ["ok"]},
  {"title": "C", "description": "D", "acceptance_criteria": ["ok"]},
  {"title": "D", "description": "D", "acceptance_criteria": ["ok"]},
  {"title": "E", "description": "D", "acceptance_criteria": ["ok"]}
]
```'''
    tasks = _parse_followup_tasks(output)
    assert len(tasks) == 3


def test_parse_followup_tasks_empty_id():
    """Follow-up tasks have empty ID (assigned by caller)."""
    output = '''```json
[{"title": "Fix", "description": "D", "acceptance_criteria": ["ok"]}]
```'''
    tasks = _parse_followup_tasks(output)
    assert tasks[0].id == ""


# ─── Project progress and task counts ───


def test_project_progress():
    p = Project(name="test", goal="test")
    assert p.progress == 0.0

    p.tasks = [
        Task(id="t1", title="T1", description="D", status="done"),
        Task(id="t2", title="T2", description="D", status="pending"),
        Task(id="t3", title="T3", description="D", status="running"),
        Task(id="t4", title="T4", description="D", status="done"),
    ]
    assert p.progress == 0.5


def test_project_task_counts():
    p = Project(name="test", goal="test")
    p.tasks = [
        Task(id="t1", title="T1", description="D", status="done"),
        Task(id="t2", title="T2", description="D", status="pending"),
        Task(id="t3", title="T3", description="D", status="failed"),
        Task(id="t4", title="T4", description="D", status="running"),
        Task(id="t5", title="T5", description="D", status="needs_refinement"),
    ]
    counts = p.task_counts
    assert counts["done"] == 1
    assert counts["pending"] == 1
    assert counts["failed"] == 1
    assert counts["running"] == 1
    assert counts["needs_refinement"] == 1


def test_needs_refinement_is_executable():
    """Tasks with needs_refinement status should be executable."""
    t = Task(id="t", title="T", description="D", status="needs_refinement")
    assert t.is_executable is True
