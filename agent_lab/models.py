"""Data models for agent and team definitions."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

REPORT_TOOLS = ["Read", "Grep", "Glob", "Bash"]
CODE_TOOLS = ["Read", "Grep", "Glob", "Bash", "Edit", "Write"]


@dataclass
class AgentDef:
    name: str
    role: str
    task: Optional[str] = None  # per-agent task (overrides team task if set)
    mode: str = "code"  # "code" (can edit files) or "report" (read-only)
    model: str = "sonnet"
    tools: Optional[List[str]] = None
    depends_on: Optional[List[str]] = None
    allowed_tools: Optional[List[str]] = None
    disallowed_tools: Optional[List[str]] = None
    effort: str = "high"
    timeout: int = 600  # seconds, per-agent
    # Cache
    cache_ttl: int = 0  # seconds, 0 = disabled
    # Memory layer
    context_mode: str = "full"  # "full", "summary", "relevant"
    max_context_lines: int = 500
    # Review loop
    review_by: Optional[str] = None  # agent name that reviews this agent's output
    max_review_loops: int = 0  # 0 = no review
    review_criteria: Optional[str] = None
    # Execution sandbox
    verify_command: Optional[str] = None  # command to verify output (e.g. "pytest")
    max_verify_retries: int = 2
    # Dynamic dependencies
    dynamic: bool = False  # if True, only activated via directives
    # Scheduler
    priority: str = "normal"  # "critical", "high", "normal", "low"
    # Custom tools
    custom_tools: Optional[List[Any]] = None  # list of tool defs (dicts or strings)
    # Output validators
    validators: Optional[List[Any]] = None  # list of validator defs
    max_validation_retries: int = 2

    @property
    def system_prompt(self) -> str:
        if self.mode == "code":
            return (
                f"You are '{self.name}'. Your role: {self.role}\n\n"
                "You MUST make actual changes to the code. "
                "Read files, understand the codebase, then edit/create files as needed. "
                "Do the work — don't just describe what should be done.\n"
                "After making changes, briefly summarize what you did."
            )
        return (
            f"You are '{self.name}'. Your role: {self.role}\n\n"
            "Analyze and report. Do NOT modify any files. "
            "Be concise and focused. Output only what's relevant to your role."
        )

    @property
    def effective_tools(self) -> Optional[List[str]]:
        if self.allowed_tools:
            return self.allowed_tools
        if self.mode == "report":
            return REPORT_TOOLS
        return CODE_TOOLS


@dataclass
class TeamDef:
    name: str
    task: str
    agents: List[AgentDef]
    work_dir: str = "."
    strategy: str = "pipeline"  # "pipeline" (wave-based) or "orchestrated" (orchestrator decides)
    orchestrator: Optional[str] = None  # agent name that acts as orchestrator
    # Dynamic dependencies
    allow_dynamic_deps: bool = False
    # Smart merge
    smart_merge: bool = False
    # Shared state
    shared_state: Optional[Dict[str, Any]] = None  # initial state schema
    # Budget
    budget_tokens: int = 0  # 0 = unlimited
    # Adaptive runtime
    goals: Optional[List[Dict[str, Any]]] = None
    stop: Optional[Dict[str, Any]] = None
    system_agents: Optional[Dict[str, str]] = None  # {"controller": "name", "evaluator": "name", ...}

    def get_agent(self, name: str) -> Optional[AgentDef]:
        for agent in self.agents:
            if agent.name == name:
                return agent
        return None

    @property
    def has_parallel_coders(self) -> bool:
        """Check if any wave has multiple code-mode agents."""
        for wave in self.execution_order():
            coders = [a for a in wave if a.mode == "code"]
            if len(coders) > 1:
                return True
        return False

    def execution_order(self, include_dynamic: bool = False) -> List[List[AgentDef]]:
        """Return agents grouped by execution wave (respecting depends_on).

        Dynamic agents are excluded unless include_dynamic=True or
        allow_dynamic_deps is False (backward compat: all agents run).
        """
        resolved = set()
        waves = []

        remaining = [
            a for a in self.agents
            if include_dynamic or not a.dynamic or not self.allow_dynamic_deps
        ]
        remaining = list(remaining)

        while remaining:
            wave = []
            for agent in remaining:
                deps = set(agent.depends_on or [])
                if deps.issubset(resolved):
                    wave.append(agent)

            if not wave:
                wave = remaining[:]

            for agent in wave:
                resolved.add(agent.name)
                remaining.remove(agent)

            waves.append(wave)

        return waves


def load_team(path: str) -> TeamDef:
    """Load a team definition from a YAML file."""
    with open(path) as f:
        data = yaml.safe_load(f)

    agents = []
    for agent_data in data.get("agents", []):
        agents.append(AgentDef(**agent_data))

    return TeamDef(
        name=data["name"],
        task=data["task"],
        agents=agents,
        work_dir=data.get("work_dir", "."),
        strategy=data.get("strategy", "pipeline"),
        orchestrator=data.get("orchestrator"),
        allow_dynamic_deps=data.get("allow_dynamic_deps", False),
        smart_merge=data.get("smart_merge", False),
        shared_state=data.get("shared_state"),
        budget_tokens=data.get("budget_tokens", 0),
        goals=data.get("goals"),
        stop=data.get("stop"),
        system_agents=data.get("system_agents"),
    )
