"""FastAPI web application for Agent Lab."""

import asyncio
import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

import yaml
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from ..models import load_team
from .api_models import TeamSchema, ValidationResponse
from .async_runner import run_team_streaming

STATIC_DIR = Path(__file__).parent / "static"


def create_app(teams_dir: str = ".") -> FastAPI:
    app = FastAPI(title="Agent Lab")
    teams_path = Path(teams_dir).resolve()
    history_path = teams_path / ".agent-lab-history"
    history_path.mkdir(exist_ok=True)

    # ─── Feature 15: Persistent logging ───
    log_file = teams_path / ".agent-lab.log"
    logger = logging.getLogger("agent-lab")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        fh = logging.FileHandler(str(log_file), encoding="utf-8")
        fh.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
        ))
        logger.addHandler(fh)
    logger.info("Agent Lab started, teams_dir=%s", teams_path)

    # Track active run for cancellation
    active_run = {"task": None, "processes": []}

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    async def index():
        return (STATIC_DIR / "index.html").read_text()

    # ─── Team CRUD ───

    @app.get("/api/teams")
    async def list_teams():
        files = sorted(teams_path.glob("*.yaml")) + sorted(teams_path.glob("*.yml"))
        result = []
        for f in files:
            try:
                team = load_team(str(f))
                result.append({
                    "filename": f.name,
                    "name": team.name,
                    "agent_count": len(team.agents),
                    "task": team.task[:100],
                    "strategy": team.strategy,
                })
            except Exception:
                result.append({"filename": f.name, "name": f.stem, "error": True})
        return result

    @app.get("/api/teams/{filename}")
    async def get_team(filename: str):
        filepath = (teams_path / filename).resolve()
        if not str(filepath).startswith(str(teams_path)):
            return JSONResponse({"error": "Invalid filename"}, status_code=400)
        if not filepath.exists():
            return {"error": "Not found"}
        team = load_team(str(filepath))
        return TeamSchema.from_team_def(team).dict()

    @app.post("/api/teams")
    async def save_team(team: TeamSchema, filename: Optional[str] = None):
        fname = filename or f"{team.name}.yaml"
        filepath = teams_path / fname

        data = {
            "name": team.name,
            "task": team.task,
            "work_dir": team.work_dir,
            "strategy": team.strategy,
        }
        if team.orchestrator:
            data["orchestrator"] = team.orchestrator
        if team.allow_dynamic_deps:
            data["allow_dynamic_deps"] = True
        if team.smart_merge:
            data["smart_merge"] = True
        if team.shared_state:
            data["shared_state"] = team.shared_state
        if team.budget_tokens > 0:
            data["budget_tokens"] = team.budget_tokens
        if team.goals:
            data["goals"] = team.goals
        if team.stop:
            data["stop"] = team.stop
        if team.system_agents:
            data["system_agents"] = team.system_agents
        data["agents"] = []
        for a in team.agents:
            agent_data = {"name": a.name, "role": a.role, "mode": a.mode, "model": a.model}
            if a.task:
                agent_data["task"] = a.task
            if a.depends_on:
                agent_data["depends_on"] = a.depends_on
            if a.allowed_tools:
                agent_data["allowed_tools"] = a.allowed_tools
            if a.effort != "high":
                agent_data["effort"] = a.effort
            if a.timeout != 600:
                agent_data["timeout"] = a.timeout
            if a.cache_ttl > 0:
                agent_data["cache_ttl"] = a.cache_ttl
            if a.context_mode != "full":
                agent_data["context_mode"] = a.context_mode
            if a.max_context_lines != 500:
                agent_data["max_context_lines"] = a.max_context_lines
            if a.review_by:
                agent_data["review_by"] = a.review_by
            if a.max_review_loops > 0:
                agent_data["max_review_loops"] = a.max_review_loops
            if a.review_criteria:
                agent_data["review_criteria"] = a.review_criteria
            if a.verify_command:
                agent_data["verify_command"] = a.verify_command
            if a.max_verify_retries != 2:
                agent_data["max_verify_retries"] = a.max_verify_retries
            if a.dynamic:
                agent_data["dynamic"] = True
            if a.priority != "normal":
                agent_data["priority"] = a.priority
            if a.custom_tools:
                agent_data["custom_tools"] = a.custom_tools
            if a.validators:
                agent_data["validators"] = a.validators
            if a.max_validation_retries != 2:
                agent_data["max_validation_retries"] = a.max_validation_retries
            data["agents"].append(agent_data)

        with open(filepath, "w") as f:
            yaml.dump(data, f, default_flow_style=False, sort_keys=False, allow_unicode=True)

        return {"saved": fname}

    @app.delete("/api/teams/{filename}")
    async def delete_team(filename: str):
        filepath = (teams_path / filename).resolve()
        if not str(filepath).startswith(str(teams_path)):
            return JSONResponse({"error": "Invalid filename"}, status_code=400)
        if filepath.exists():
            filepath.unlink()
            return {"deleted": filename}
        return {"error": "Not found"}

    @app.post("/api/teams/validate")
    async def validate_team(team: TeamSchema):
        try:
            team_def = team.to_team_def()
            waves = team_def.execution_order()
            wave_names = [[a.name for a in wave] for wave in waves]
            return ValidationResponse(valid=True, waves=wave_names)
        except Exception as e:
            return ValidationResponse(valid=False, error=str(e))

    # ─── Dry Run ───

    @app.post("/api/teams/dry-run")
    async def dry_run(team: TeamSchema):
        """Simulate execution without actually running agents."""
        try:
            team_def = team.to_team_def()

            if team_def.strategy == "orchestrated":
                if not team_def.orchestrator:
                    return {"valid": False, "error": "No orchestrator set"}
                orch = team_def.get_agent(team_def.orchestrator)
                if not orch:
                    return {"valid": False, "error": f"Orchestrator '{team_def.orchestrator}' not found"}
                workers = [a for a in team_def.agents if a.name != team_def.orchestrator]
                return {
                    "valid": True,
                    "strategy": "orchestrated",
                    "orchestrator": orch.name,
                    "workers": [{"name": w.name, "role": w.role, "mode": w.mode, "model": w.model} for w in workers],
                    "estimated_calls": f"1 orchestrator + {len(workers)} workers available",
                }

            waves = team_def.execution_order()
            plan = []
            for i, wave in enumerate(waves):
                plan.append({
                    "wave": i + 1,
                    "parallel": len(wave) > 1,
                    "agents": [{
                        "name": a.name,
                        "mode": a.mode,
                        "model": a.model,
                        "timeout": a.timeout,
                        "has_task": bool(a.task),
                        "depends_on": a.depends_on or [],
                        "tools": a.effective_tools,
                    } for a in wave],
                })

            total_agents = sum(len(w["agents"]) for w in plan)
            return {
                "valid": True,
                "strategy": "pipeline",
                "waves": plan,
                "total_agents": total_agents,
                "total_waves": len(plan),
            }
        except Exception as e:
            return {"valid": False, "error": str(e)}

    # ─── Run History ───

    @app.get("/api/history")
    async def list_history():
        runs = []
        for f in sorted(history_path.glob("*.json"), reverse=True)[:50]:
            try:
                data = json.loads(f.read_text())
                runs.append({
                    "id": f.stem,
                    "team_name": data.get("team_name", "?"),
                    "started_at": data.get("started_at", ""),
                    "duration": data.get("duration"),
                    "status": data.get("status", "unknown"),
                    "agent_count": len(data.get("results", [])),
                })
            except Exception:
                pass
        return runs

    @app.get("/api/history/{run_id}")
    async def get_run(run_id: str):
        filepath = history_path / f"{run_id}.json"
        if not filepath.exists():
            return {"error": "Not found"}
        return json.loads(filepath.read_text())

    @app.delete("/api/history/{run_id}")
    async def delete_run(run_id: str):
        filepath = history_path / f"{run_id}.json"
        if filepath.exists():
            filepath.unlink()
            return {"deleted": run_id}
        return {"error": "Not found"}

    # ─── Feature 17: Template Library ───

    @app.get("/api/templates")
    async def list_templates():
        return [
            {
                "id": "code-review",
                "name": "Code Review",
                "task": "Review the codebase for issues and fix them",
                "strategy": "pipeline",
                "work_dir": ".",
                "agents": [
                    {"name": "security-reviewer", "role": "Review code for security vulnerabilities, injection risks, and auth issues", "mode": "report", "model": "sonnet"},
                    {"name": "perf-reviewer", "role": "Review code for performance issues, N+1 queries, memory leaks", "mode": "report", "model": "sonnet"},
                    {"name": "quality-reviewer", "role": "Review code for clarity, maintainability, test coverage, and best practices", "mode": "report", "model": "sonnet"},
                    {"name": "fixer", "role": "Fix all issues found by the reviewers", "mode": "code", "model": "sonnet", "depends_on": ["security-reviewer", "perf-reviewer", "quality-reviewer"]},
                ],
            },
            {
                "id": "build-feature",
                "name": "Build Feature",
                "task": "Implement a new feature end-to-end",
                "strategy": "pipeline",
                "work_dir": ".",
                "agents": [
                    {"name": "planner", "role": "Analyze requirements, explore codebase, create a detailed implementation plan", "mode": "report", "model": "sonnet"},
                    {"name": "developer", "role": "Implement the feature following the plan", "mode": "code", "model": "sonnet", "depends_on": ["planner"]},
                    {"name": "tester", "role": "Write tests for the new feature and verify correctness", "mode": "code", "model": "sonnet", "depends_on": ["developer"]},
                    {"name": "reviewer", "role": "Review the implementation and tests, fix any issues", "mode": "code", "model": "sonnet", "depends_on": ["tester"]},
                ],
            },
            {
                "id": "brainstorm",
                "name": "Brainstorm",
                "task": "Brainstorm and refine ideas for the given topic",
                "strategy": "pipeline",
                "work_dir": ".",
                "agents": [
                    {"name": "innovator", "role": "Generate creative and unconventional ideas, think outside the box", "mode": "report", "model": "sonnet"},
                    {"name": "critic", "role": "Critically evaluate each idea, find weaknesses and risks", "mode": "report", "model": "sonnet", "depends_on": ["innovator"]},
                    {"name": "pragmatist", "role": "Synthesize feedback into actionable, realistic recommendations", "mode": "report", "model": "sonnet", "depends_on": ["critic"]},
                ],
            },
            {
                "id": "smart-team",
                "name": "Smart Team (Orchestrated)",
                "task": "Complete the given task using the best approach",
                "strategy": "orchestrated",
                "orchestrator": "coordinator",
                "work_dir": ".",
                "agents": [
                    {"name": "coordinator", "role": "Coordinate the team, decide which workers to call and when", "mode": "code", "model": "sonnet"},
                    {"name": "analyst", "role": "Analyze requirements, explore codebase, research solutions", "mode": "report", "model": "sonnet"},
                    {"name": "coder", "role": "Write and edit code to implement solutions", "mode": "code", "model": "sonnet"},
                    {"name": "tester", "role": "Write tests, run checks, verify correctness", "mode": "code", "model": "sonnet"},
                ],
            },
            {
                "id": "adaptive-fix",
                "name": "Adaptive Fix",
                "task": "Fix issues in the codebase",
                "strategy": "adaptive",
                "work_dir": ".",
                "system_agents": {"controller": "controller", "evaluator": "evaluator"},
                "goals": [{"type": "state_equals", "key": "issues_resolved", "value": True}],
                "stop": {"max_iterations": 5, "max_duration": 600},
                "shared_state": {"plan": {}, "files_modified": [], "issues": [], "issues_resolved": None},
                "agents": [
                    {"name": "controller", "role": "Decide what to fix next based on state", "mode": "report", "model": "sonnet", "effort": "medium"},
                    {"name": "evaluator", "role": "Check if fixes are complete and correct", "mode": "report", "model": "sonnet", "effort": "medium"},
                    {"name": "analyzer", "role": "Analyze problems and find root causes", "mode": "report", "model": "sonnet"},
                    {"name": "fixer", "role": "Fix the code", "mode": "code", "model": "sonnet"},
                    {"name": "verifier", "role": "Verify fixes work", "mode": "report", "model": "sonnet"},
                ],
            },
            {
                "id": "adaptive-build",
                "name": "Adaptive Build",
                "task": "Build a feature end-to-end with goal-driven loop",
                "strategy": "adaptive",
                "work_dir": ".",
                "system_agents": {"controller": "controller", "evaluator": "evaluator"},
                "goals": [
                    {"type": "state_equals", "key": "tests_passed", "value": True},
                    {"type": "state_equals", "key": "implementation_done", "value": True},
                ],
                "stop": {"max_iterations": 6, "max_duration": 900},
                "shared_state": {"plan": {}, "files_modified": [], "tests_passed": None, "implementation_done": None, "issues": []},
                "agents": [
                    {"name": "controller", "role": "Coordinate the build process", "mode": "report", "model": "sonnet", "effort": "medium"},
                    {"name": "evaluator", "role": "Evaluate quality and completeness", "mode": "report", "model": "sonnet", "effort": "medium"},
                    {"name": "architect", "role": "Design the solution", "mode": "report", "model": "sonnet"},
                    {"name": "developer", "role": "Implement the solution", "mode": "code", "model": "sonnet"},
                    {"name": "tester", "role": "Write and run tests", "mode": "code", "model": "sonnet"},
                ],
            },
        ]

    # ─── Project Management API ───

    @app.get("/api/projects")
    async def list_projects_api():
        from ..project import list_projects
        return list_projects(str(teams_path))

    @app.get("/api/projects/{name}")
    async def get_project(name: str):
        from ..project import load_project
        proj = load_project(name, str(teams_path))
        if not proj:
            return JSONResponse({"error": "Not found"}, status_code=404)
        from ..project import _project_to_dict
        data = _project_to_dict(proj)
        data["progress"] = proj.progress
        data["task_counts"] = proj.task_counts
        return data

    @app.post("/api/projects")
    async def create_project(body: dict):
        from ..project import Project, ProjectConfig, save_project
        goal = body.get("goal", "")
        name = body.get("name", "")
        mode = body.get("mode", "strict")
        model = body.get("model", "sonnet")
        if not goal:
            return JSONResponse({"error": "Goal is required"}, status_code=400)
        if not name:
            import re as _re
            name = _re.sub(r'[^a-z0-9]+', '-', goal[:40].strip().lower()).strip('-')
        config = ProjectConfig(model=model, mode=mode)
        proj = Project(name=name, goal=goal, work_dir=str(teams_path), config=config)
        save_project(proj)
        return {"name": proj.name, "status": proj.status}

    @app.delete("/api/projects/{name}")
    async def delete_project_api(name: str):
        from ..project import delete_project
        if delete_project(name, str(teams_path)):
            return {"deleted": name}
        return JSONResponse({"error": "Not found"}, status_code=404)

    # Track active project run
    active_project_run = {"task": None, "cancel": False}

    @app.websocket("/ws/project")
    async def ws_project(ws: WebSocket):
        """WebSocket for running a project with real-time updates."""
        await ws.accept()
        try:
            while True:
                data = await ws.receive_json()

                if data["type"] == "project_start":
                    project_name = data.get("name", "")
                    goal = data.get("goal", "")
                    mode = data.get("mode", "strict")
                    model = data.get("model", "sonnet")
                    permission_mode = data.get("permission_mode", "default")

                    from ..project import Project, ProjectConfig, load_project, save_project

                    proj = None
                    if project_name:
                        proj = load_project(project_name, str(teams_path))

                    if not proj:
                        if not goal:
                            await ws.send_json({"type": "error", "message": "Goal is required"})
                            continue
                        import re as _re
                        name = project_name or _re.sub(
                            r'[^a-z0-9]+', '-', goal[:40].strip().lower()
                        ).strip('-')
                        config = ProjectConfig(
                            model=model, mode=mode,
                            permission_mode=permission_mode,
                        )
                        proj = Project(
                            name=name, goal=goal,
                            work_dir=str(teams_path), config=config,
                        )
                        save_project(proj)

                    active_project_run["cancel"] = False

                    # Queue for thread-safe event passing
                    import queue
                    event_queue = queue.Queue()

                    # Callbacks push events to queue (thread-safe)
                    def on_task_start(task):
                        event_queue.put({
                            "type": "task_start",
                            "task_id": task.id,
                            "title": task.title,
                            "attempt": task.attempts,
                        })

                    def on_task_done(task, review):
                        event_queue.put({
                            "type": "task_done",
                            "task_id": task.id,
                            "title": task.title,
                            "success": review.success,
                            "confidence": task.confidence,
                            "summary": review.result.summary if review.result else "",
                        })

                    def on_info(msg):
                        event_queue.put({
                            "type": "info",
                            "message": msg,
                        })

                    def on_agent_start(name, wave_idx, total_waves):
                        event_queue.put({
                            "type": "agent_start",
                            "agent": name,
                            "wave": wave_idx,
                        })

                    def on_agent_done(result):
                        event_queue.put({
                            "type": "agent_done",
                            "agent": result.agent_name,
                            "success": result.success,
                            "duration": result.duration,
                        })

                    try:
                        # Send initial project state
                        from ..project import _project_to_dict
                        await ws.send_json({
                            "type": "project_state",
                            "project": _project_to_dict(proj),
                            "progress": proj.progress,
                            "task_counts": proj.task_counts,
                        })

                        from ..manager import run_project as _run_project

                        loop = asyncio.get_event_loop()
                        run_task = loop.run_in_executor(
                            None,
                            lambda: _run_project(
                                proj,
                                on_task_start=on_task_start,
                                on_task_done=on_task_done,
                                on_info=on_info,
                                on_agent_start=on_agent_start,
                                on_agent_done=on_agent_done,
                            ),
                        )
                        active_project_run["task"] = run_task

                        # Drain queue while run_project executes in thread
                        while not run_task.done():
                            await asyncio.sleep(0.3)
                            while not event_queue.empty():
                                try:
                                    evt = event_queue.get_nowait()
                                    await ws.send_json(evt)
                                except Exception:
                                    pass

                        # Drain remaining events
                        while not event_queue.empty():
                            try:
                                evt = event_queue.get_nowait()
                                await ws.send_json(evt)
                            except Exception:
                                pass

                        result_proj = run_task.result()

                        # Send final state
                        await ws.send_json({
                            "type": "project_complete",
                            "project": _project_to_dict(result_proj),
                            "progress": result_proj.progress,
                            "task_counts": result_proj.task_counts,
                            "status": result_proj.status,
                        })

                    except Exception as e:
                        logger.error("Project run error: %s", e)
                        await ws.send_json({"type": "error", "message": str(e)})

                    active_project_run["task"] = None

                elif data["type"] == "project_cancel":
                    active_project_run["cancel"] = True

        except WebSocketDisconnect:
            active_project_run["cancel"] = True

    # ─── Helpers ───

    def _kill_active_processes(processes: list):
        """Kill all tracked subprocesses to prevent orphans."""
        for proc in list(processes):
            try:
                if proc.returncode is None:
                    proc.kill()
            except (ProcessLookupError, OSError):
                pass
        processes.clear()

    # ─── WebSocket Run ───

    @app.websocket("/ws/run")
    async def ws_run(ws: WebSocket):
        await ws.accept()
        try:
            while True:
                data = await ws.receive_json()

                if data["type"] == "run_start":
                    team_schema = TeamSchema(**data["team"])
                    team_def = team_schema.to_team_def()
                    permission_mode = data.get("permission_mode", "default")
                    logger.info(
                        "Run started: team=%s strategy=%s agents=%d",
                        team_def.name, team_def.strategy, len(team_def.agents),
                    )

                    # Prepare run record
                    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
                    run_record = {
                        "id": run_id,
                        "team_name": team_def.name,
                        "team": data["team"],
                        "started_at": datetime.now().isoformat(),
                        "status": "running",
                        "results": [],
                        "agent_outputs": {},
                    }

                    active_run["processes"] = []

                    async def send_event(event: dict):
                        # Collect results for history
                        if event.get("type") == "agent_start":
                            logger.info("Agent started: %s", event.get("agent"))
                        if event.get("type") == "agent_done":
                            logger.info(
                                "Agent finished: %s exit_code=%s duration=%.1fs",
                                event["agent"], event["exit_code"], event["duration"],
                            )
                            run_record["results"].append({
                                "agent_name": event["agent"],
                                "exit_code": event["exit_code"],
                                "duration": event["duration"],
                                "retry_count": event.get("retry_count", 0),
                                "token_count": event.get("token_count"),
                            })
                            run_record["agent_outputs"][event["agent"]] = event.get("output", "")

                        try:
                            await ws.send_json(event)
                        except Exception:
                            pass

                    # Send run_id to client
                    await ws.send_json({"type": "run_id", "run_id": run_id})

                    try:
                        run_task = asyncio.create_task(
                            run_team_streaming(
                                team_def,
                                on_event=send_event,
                                permission_mode=permission_mode,
                                active_processes=active_run["processes"],
                            )
                        )
                        active_run["task"] = run_task
                        await run_task
                        run_record["status"] = "completed"
                    except asyncio.CancelledError:
                        run_record["status"] = "cancelled"
                        logger.info("Run cancelled: team=%s", team_def.name)
                        await ws.send_json({"type": "run_cancelled"})
                    except Exception as e:
                        run_record["status"] = "error"
                        logger.error("Run error: team=%s error=%s", team_def.name, e)
                        await ws.send_json({"type": "error", "message": str(e)})

                    # Save to history
                    run_record["duration"] = (
                        datetime.now() - datetime.fromisoformat(run_record["started_at"])
                    ).total_seconds()

                    run_file = history_path / f"{run_id}.json"
                    run_file.write_text(json.dumps(run_record, ensure_ascii=False, indent=2))

                    active_run["task"] = None

                elif data["type"] == "run_cancel":
                    if active_run["task"] and not active_run["task"].done():
                        _kill_active_processes(active_run["processes"])
                        active_run["task"].cancel()
                        await ws.send_json({"type": "info", "message": "Cancelling..."})

        except WebSocketDisconnect:
            # Cancel running task and kill subprocesses on disconnect
            _kill_active_processes(active_run["processes"])
            if active_run["task"] and not active_run["task"].done():
                active_run["task"].cancel()

    return app
