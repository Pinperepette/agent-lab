"""Tests for the project management data models and persistence."""

import json
import tempfile
from pathlib import Path

import pytest

from agent_lab.project import (
    Project, ProjectConfig, Task, TaskResult, ExecutionRecord,
    save_project, load_project, list_projects, delete_project,
    _sanitize_name, _project_to_dict, _dict_to_project,
)


# ─── Task tests ───


def test_task_is_executable():
    t = Task(id="task-001", title="Test", description="Desc")
    assert t.is_executable is True

    t.status = "done"
    assert t.is_executable is False

    t.status = "pending"
    t.attempts = 2
    t.max_attempts = 2
    assert t.is_executable is False


def test_task_is_terminal():
    t = Task(id="task-001", title="Test", description="Desc")
    assert t.is_terminal is False

    t.status = "done"
    assert t.is_terminal is True

    t.status = "failed"
    assert t.is_terminal is True


def test_task_acceptance_criteria():
    t = Task(
        id="task-001", title="Test", description="Desc",
        acceptance_criteria=["pytest passes", "file exists"],
    )
    assert len(t.acceptance_criteria) == 2


def test_task_failure_reasons():
    t = Task(id="task-001", title="Test", description="Desc")
    t.failure_reasons.append("tests failed")
    t.failure_reasons.append("import error")
    assert len(t.failure_reasons) == 2


# ─── Project tests ───


def test_project_has_pending_tasks():
    p = Project(name="test", goal="test goal")
    assert p.has_pending_tasks() is False

    p.tasks = [Task(id="task-001", title="T1", description="D1")]
    assert p.has_pending_tasks() is True

    p.tasks[0].status = "done"
    assert p.has_pending_tasks() is False


def test_project_all_tasks_done():
    p = Project(name="test", goal="test goal")
    p.tasks = [
        Task(id="task-001", title="T1", description="D1", status="done"),
        Task(id="task-002", title="T2", description="D2", status="done"),
    ]
    assert p.all_tasks_done() is True

    p.tasks[1].status = "pending"
    assert p.all_tasks_done() is False


def test_project_completed_task_ids():
    p = Project(name="test", goal="test goal")
    p.tasks = [
        Task(id="task-001", title="T1", description="D1", status="done"),
        Task(id="task-002", title="T2", description="D2", status="pending"),
    ]
    assert p.completed_task_ids() == {"task-001"}


def test_project_compute_priorities():
    p = Project(name="test", goal="test goal")
    p.tasks = [
        Task(id="task-001", title="T1", description="D1", goal_type="fix"),
        Task(id="task-002", title="T2", description="D2", depends_on=["task-001"]),
        Task(id="task-003", title="T3", description="D3", depends_on=["task-001"]),
    ]
    p.compute_priorities()
    # task-001 blocks 2 others (20 points) + fix bonus (5) = 25
    assert p.tasks[0].priority == 25
    # task-002 and task-003 block nobody
    assert p.tasks[1].priority == 0
    assert p.tasks[2].priority == 0


def test_project_next_task_id():
    p = Project(name="test", goal="test goal")
    assert p.next_task_id() == "task-001"
    p.tasks = [Task(id="task-001", title="T1", description="D1")]
    assert p.next_task_id() == "task-002"


# ─── Sanitize ───


def test_sanitize_name():
    assert _sanitize_name("auth-refactor") == "auth-refactor"
    assert _sanitize_name("Fix Tests!") == "fix-tests"
    assert _sanitize_name("  hello world  ") == "hello-world"


# ─── Persistence ───


def test_save_and_load_project():
    with tempfile.TemporaryDirectory() as tmpdir:
        p = Project(
            name="test-proj",
            goal="Fix everything",
            work_dir=tmpdir,
            config=ProjectConfig(model="haiku"),
        )
        p.tasks = [
            Task(
                id="task-001",
                title="Fix tests",
                description="Run pytest and fix",
                acceptance_criteria=["pytest passes"],
                files_expected=["tests/test_main.py"],
            ),
            Task(
                id="task-002",
                title="Add validation",
                description="Add input validation",
                depends_on=["task-001"],
                status="done",
                result=TaskResult(
                    success=True,
                    summary="Added validation",
                    files_modified=["src/api.py"],
                ),
            ),
        ]
        p.history = [
            ExecutionRecord(
                task_id="task-002",
                run_id="20260321_120000_000000",
                started_at="2026-03-21T12:00:00+00:00",
                duration=42.5,
                goals_met=True,
                iterations=3,
            ),
        ]

        save_project(p)

        loaded = load_project("test-proj", tmpdir)
        assert loaded is not None
        assert loaded.name == "test-proj"
        assert loaded.goal == "Fix everything"
        assert loaded.config.model == "haiku"
        assert len(loaded.tasks) == 2
        assert loaded.tasks[0].acceptance_criteria == ["pytest passes"]
        assert loaded.tasks[0].files_expected == ["tests/test_main.py"]
        assert loaded.tasks[1].status == "done"
        assert loaded.tasks[1].result.success is True
        assert len(loaded.history) == 1
        assert loaded.history[0].goals_met is True


def test_list_projects():
    with tempfile.TemporaryDirectory() as tmpdir:
        for name in ["proj-a", "proj-b"]:
            p = Project(name=name, goal=f"Goal for {name}", work_dir=tmpdir)
            p.tasks = [Task(id="task-001", title="T", description="D")]
            save_project(p)

        projects = list_projects(tmpdir)
        assert len(projects) == 2
        names = {p["name"] for p in projects}
        assert "proj-a" in names
        assert "proj-b" in names


def test_list_projects_empty():
    with tempfile.TemporaryDirectory() as tmpdir:
        assert list_projects(tmpdir) == []


def test_delete_project():
    with tempfile.TemporaryDirectory() as tmpdir:
        p = Project(name="to-delete", goal="Delete me", work_dir=tmpdir)
        save_project(p)

        assert load_project("to-delete", tmpdir) is not None
        assert delete_project("to-delete", tmpdir) is True
        assert load_project("to-delete", tmpdir) is None
        assert delete_project("nonexistent", tmpdir) is False


def test_load_nonexistent_project():
    with tempfile.TemporaryDirectory() as tmpdir:
        assert load_project("nope", tmpdir) is None


# ─── Serialization roundtrip ───


def test_serialization_roundtrip():
    p = Project(
        name="roundtrip",
        goal="Test roundtrip",
        context={
            "facts": ["uses JWT"],
            "open_issues": ["no rate limiting"],
            "files_touched": ["src/auth.py"],
            "last_diff_summary": "1 file changed",
        },
    )
    p.tasks = [
        Task(
            id="task-001",
            title="T1",
            description="D1",
            acceptance_criteria=["pytest passes"],
            failure_reasons=["import error"],
            priority=15,
        ),
    ]

    d = _project_to_dict(p)
    p2 = _dict_to_project(d)

    assert p2.name == "roundtrip"
    assert p2.context["facts"] == ["uses JWT"]
    assert p2.tasks[0].acceptance_criteria == ["pytest passes"]
    assert p2.tasks[0].failure_reasons == ["import error"]
    assert p2.tasks[0].priority == 15
