"""Project and task models for the management layer.

A Project is a long-running goal broken into Tasks.
Each Task maps to one adaptive run (one call to run_team_adaptive).
Projects persist to .agent-lab-projects/<name>/project.json.
"""

import json
import re
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class ProjectConfig:
    """Configuration for a project."""
    model: str = "sonnet"
    permission_mode: str = "default"
    max_tasks: int = 10
    max_task_attempts: int = 2
    max_iterations_per_task: int = 5
    max_duration_per_task: int = 600
    budget_tokens_per_task: int = 0  # 0 = unlimited
    # Cost-awareness: total budget for the entire project
    budget_tokens_total: int = 0  # 0 = unlimited
    # Max time per-task before auto-skip (seconds)
    skip_task_after: int = 900
    # Enable git snapshots for rollback
    enable_snapshots: bool = True
    # Exploration mode: strict (no explorer), hybrid (explore + execute), explore (ideas only)
    mode: str = "strict"


@dataclass
class TaskResult:
    """Result of a completed task execution."""
    success: bool
    summary: str
    files_modified: List[str] = field(default_factory=list)
    tests_passed: Optional[bool] = None
    issues_found: List[str] = field(default_factory=list)
    # Cost tracking
    tokens_used: int = 0
    duration: float = 0.0


@dataclass
class ExecutionRecord:
    """Record of one adaptive run for a task."""
    task_id: str
    run_id: str
    started_at: str
    duration: float
    goals_met: bool
    iterations: int
    final_state: Dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    agent_results: List[Dict[str, Any]] = field(default_factory=list)
    # Cost tracking
    tokens_used: int = 0
    # Snapshot for rollback
    snapshot_ref: str = ""  # git commit SHA or tag before this run


@dataclass
class Task:
    """A unit of work within a project."""
    id: str
    title: str
    description: str
    status: str = "pending"  # pending | running | done | failed | blocked
    depends_on: List[str] = field(default_factory=list)
    result: Optional[TaskResult] = None
    attempts: int = 0
    max_attempts: int = 2
    goal_type: str = "generic"  # generic | fix | build | test | debug
    # Domain adapter: decided at decomposition, not guessed at runtime
    adapter_type: str = "code"  # code | web | data | content
    # Machine-checkable acceptance criteria
    acceptance_criteria: List[str] = field(default_factory=list)
    files_expected: List[str] = field(default_factory=list)
    # Failure tracking for smart retry
    failure_reasons: List[str] = field(default_factory=list)
    # Priority for dynamic scheduling (higher = run first)
    priority: int = 0
    # Confidence score (0.0 - 1.0): computed after execution
    confidence: float = 0.0

    @property
    def is_executable(self) -> bool:
        return self.status in ("pending", "needs_refinement") and self.attempts < self.max_attempts

    @property
    def is_terminal(self) -> bool:
        return self.status in ("done", "failed", "blocked")

    @property
    def blocks_count(self) -> int:
        """How many other tasks depend on this one (for priority scoring)."""
        return 0  # Computed externally by Project


@dataclass
class Project:
    """A long-running goal broken into tasks."""
    name: str
    goal: str
    work_dir: str = "."
    tasks: List[Task] = field(default_factory=list)
    history: List[ExecutionRecord] = field(default_factory=list)
    status: str = "active"  # active | completed | failed | paused
    config: ProjectConfig = field(default_factory=ProjectConfig)
    context: Dict[str, Any] = field(default_factory=lambda: {
        "facts": [],            # Verified facts: ["auth uses JWT", "DB is PostgreSQL"]
        "open_issues": [],      # Unresolved: ["rate limiting not implemented"]
        "files_touched": [],    # Files modified across all tasks
        "last_diff_summary": "", # Summary of last execution's diff
    })
    # Cost tracking (cumulative across all runs)
    total_tokens: int = 0
    total_duration: float = 0.0
    created_at: str = ""
    updated_at: str = ""

    def __post_init__(self):
        now = _now()
        if not self.created_at:
            self.created_at = now
        if not self.updated_at:
            self.updated_at = now

    def has_pending_tasks(self) -> bool:
        return any(t.is_executable for t in self.tasks)

    def all_tasks_done(self) -> bool:
        return bool(self.tasks) and all(t.status == "done" for t in self.tasks)

    @property
    def progress(self) -> float:
        """Project completion percentage (0.0 - 1.0)."""
        if not self.tasks:
            return 0.0
        done = sum(1 for t in self.tasks if t.status == "done")
        return done / len(self.tasks)

    @property
    def task_counts(self) -> Dict[str, int]:
        """Count tasks by status."""
        counts = {"pending": 0, "running": 0, "done": 0, "failed": 0,
                  "needs_refinement": 0, "blocked": 0}
        for t in self.tasks:
            counts[t.status] = counts.get(t.status, 0) + 1
        return counts

    def get_task(self, task_id: str) -> Optional[Task]:
        for t in self.tasks:
            if t.id == task_id:
                return t
        return None

    def completed_task_ids(self) -> set:
        return {t.id for t in self.tasks if t.status == "done"}

    def next_task_id(self) -> str:
        return f"task-{len(self.tasks) + 1:03d}"

    @property
    def is_over_budget(self) -> bool:
        """Check if project has exceeded total token budget."""
        if self.config.budget_tokens_total <= 0:
            return False
        return self.total_tokens >= self.config.budget_tokens_total

    @property
    def tokens_remaining(self) -> int:
        """Tokens left in total budget. -1 if unlimited."""
        if self.config.budget_tokens_total <= 0:
            return -1
        return max(0, self.config.budget_tokens_total - self.total_tokens)

    @property
    def cost_per_task_avg(self) -> float:
        """Average tokens per completed task."""
        done = [t for t in self.tasks if t.status == "done" and t.result]
        if not done:
            return 0
        total = sum(t.result.tokens_used for t in done if t.result)
        return total / len(done)

    def compute_priorities(self):
        """Score tasks by: blocks others > critical path > cheaper."""
        # Count how many tasks each task blocks
        blocked_by = {}
        for t in self.tasks:
            for dep in t.depends_on:
                blocked_by.setdefault(dep, 0)
                blocked_by[dep] = blocked_by[dep] + 1

        for t in self.tasks:
            score = 0
            # Tasks that unblock others get priority
            score += blocked_by.get(t.id, 0) * 10
            # Fix tasks are typically faster/more critical
            if t.goal_type == "fix":
                score += 5
            # Failed tasks that can retry get slight priority (unblock pipeline)
            if t.status == "pending" and t.attempts > 0:
                score += 3
            t.priority = score

    def touch(self):
        self.updated_at = _now()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sanitize_name(name: str) -> str:
    """Sanitize project name for use as directory name."""
    return re.sub(r'[^a-zA-Z0-9_-]', '-', name).strip('-').lower()


# ─── Persistence ───


PROJECTS_DIR = ".agent-lab-projects"


def _project_dir(name: str, work_dir: str = ".") -> Path:
    return Path(work_dir) / PROJECTS_DIR / _sanitize_name(name)


def _project_file(name: str, work_dir: str = ".") -> Path:
    return _project_dir(name, work_dir) / "project.json"


def save_project(project: Project) -> Path:
    """Save project to disk."""
    project.touch()
    pdir = _project_dir(project.name, project.work_dir)
    pdir.mkdir(parents=True, exist_ok=True)

    pfile = pdir / "project.json"
    data = _project_to_dict(project)
    pfile.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    return pfile


def load_project(name: str, work_dir: str = ".") -> Optional[Project]:
    """Load a project from disk."""
    pfile = _project_file(name, work_dir)
    if not pfile.exists():
        # Try sanitized name
        pfile = _project_file(_sanitize_name(name), work_dir)
        if not pfile.exists():
            return None

    data = json.loads(pfile.read_text())
    return _dict_to_project(data)


def list_projects(work_dir: str = ".") -> List[Dict[str, Any]]:
    """List all projects in work_dir."""
    pdir = Path(work_dir) / PROJECTS_DIR
    if not pdir.exists():
        return []

    projects = []
    for d in sorted(pdir.iterdir()):
        pfile = d / "project.json"
        if pfile.exists():
            try:
                data = json.loads(pfile.read_text())
                projects.append({
                    "name": data["name"],
                    "goal": data["goal"],
                    "status": data["status"],
                    "tasks_total": len(data.get("tasks", [])),
                    "tasks_done": sum(1 for t in data.get("tasks", []) if t.get("status") == "done"),
                    "created_at": data.get("created_at", ""),
                    "updated_at": data.get("updated_at", ""),
                })
            except (json.JSONDecodeError, KeyError):
                continue
    return projects


def delete_project(name: str, work_dir: str = ".") -> bool:
    """Delete a project from disk."""
    import shutil
    pdir = _project_dir(name, work_dir)
    if pdir.exists():
        shutil.rmtree(pdir)
        return True
    return False


# ─── Serialization ───


def _project_to_dict(project: Project) -> Dict[str, Any]:
    """Convert project to serializable dict."""
    d = {
        "name": project.name,
        "goal": project.goal,
        "work_dir": project.work_dir,
        "status": project.status,
        "config": asdict(project.config),
        "context": deepcopy(project.context),
        "total_tokens": project.total_tokens,
        "total_duration": project.total_duration,
        "created_at": project.created_at,
        "updated_at": project.updated_at,
        "tasks": [],
        "history": [],
    }
    for task in project.tasks:
        td = {
            "id": task.id,
            "title": task.title,
            "description": task.description,
            "status": task.status,
            "depends_on": task.depends_on,
            "attempts": task.attempts,
            "max_attempts": task.max_attempts,
            "goal_type": task.goal_type,
            "adapter_type": task.adapter_type,
            "acceptance_criteria": task.acceptance_criteria,
            "files_expected": task.files_expected,
            "failure_reasons": task.failure_reasons,
            "priority": task.priority,
            "confidence": task.confidence,
            "result": asdict(task.result) if task.result else None,
        }
        d["tasks"].append(td)
    for rec in project.history:
        d["history"].append(asdict(rec))
    return d


def _dict_to_project(data: Dict[str, Any]) -> Project:
    """Reconstruct project from dict."""
    tasks = []
    for td in data.get("tasks", []):
        result = None
        if td.get("result"):
            result = TaskResult(**td["result"])
        tasks.append(Task(
            id=td["id"],
            title=td["title"],
            description=td["description"],
            status=td.get("status", "pending"),
            depends_on=td.get("depends_on", []),
            result=result,
            attempts=td.get("attempts", 0),
            max_attempts=td.get("max_attempts", 2),
            goal_type=td.get("goal_type", "generic"),
            adapter_type=td.get("adapter_type", "code"),
            acceptance_criteria=td.get("acceptance_criteria", []),
            files_expected=td.get("files_expected", []),
            failure_reasons=td.get("failure_reasons", []),
            priority=td.get("priority", 0),
            confidence=td.get("confidence", 0.0),
        ))

    history = []
    for rd in data.get("history", []):
        history.append(ExecutionRecord(**rd))

    config_data = data.get("config", {})
    config = ProjectConfig(**config_data) if config_data else ProjectConfig()

    return Project(
        name=data["name"],
        goal=data["goal"],
        work_dir=data.get("work_dir", "."),
        tasks=tasks,
        history=history,
        status=data.get("status", "active"),
        config=config,
        context=data.get("context", {
            "facts": [],
            "open_issues": [],
            "files_touched": [],
            "last_diff_summary": "",
        }),
        total_tokens=data.get("total_tokens", 0),
        total_duration=data.get("total_duration", 0.0),
        created_at=data.get("created_at", ""),
        updated_at=data.get("updated_at", ""),
    )
