"""Pydantic models for the web API."""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel

from ..models import AgentDef, TeamDef


class AgentSchema(BaseModel):
    name: str
    role: str
    task: Optional[str] = None
    mode: str = "code"
    model: str = "sonnet"
    depends_on: Optional[List[str]] = None
    allowed_tools: Optional[List[str]] = None
    disallowed_tools: Optional[List[str]] = None
    effort: str = "high"
    timeout: int = 600
    # Cache
    cache_ttl: int = 0
    # Memory
    context_mode: str = "full"
    max_context_lines: int = 500
    # Review
    review_by: Optional[str] = None
    max_review_loops: int = 0
    review_criteria: Optional[str] = None
    # Sandbox
    verify_command: Optional[str] = None
    max_verify_retries: int = 2
    # Dynamic
    dynamic: bool = False
    # Scheduler
    priority: str = "normal"
    # Custom tools
    custom_tools: Optional[List[Any]] = None
    # Validators
    validators: Optional[List[Any]] = None
    max_validation_retries: int = 2

    def to_agent_def(self) -> AgentDef:
        return AgentDef(
            name=self.name,
            role=self.role,
            task=self.task,
            mode=self.mode,
            model=self.model,
            depends_on=self.depends_on,
            allowed_tools=self.allowed_tools,
            disallowed_tools=self.disallowed_tools,
            effort=self.effort,
            timeout=self.timeout,
            cache_ttl=self.cache_ttl,
            context_mode=self.context_mode,
            max_context_lines=self.max_context_lines,
            review_by=self.review_by,
            max_review_loops=self.max_review_loops,
            review_criteria=self.review_criteria,
            verify_command=self.verify_command,
            max_verify_retries=self.max_verify_retries,
            dynamic=self.dynamic,
            priority=self.priority,
            custom_tools=self.custom_tools,
            validators=self.validators,
            max_validation_retries=self.max_validation_retries,
        )


class TeamSchema(BaseModel):
    name: str
    task: str
    agents: List[AgentSchema]
    work_dir: str = "."
    strategy: str = "pipeline"
    orchestrator: Optional[str] = None
    allow_dynamic_deps: bool = False
    smart_merge: bool = False
    shared_state: Optional[Dict[str, Any]] = None
    budget_tokens: int = 0
    goals: Optional[List[Any]] = None
    stop: Optional[Dict[str, Any]] = None
    system_agents: Optional[Dict[str, str]] = None

    def to_team_def(self) -> TeamDef:
        return TeamDef(
            name=self.name,
            task=self.task,
            agents=[a.to_agent_def() for a in self.agents],
            work_dir=self.work_dir,
            strategy=self.strategy,
            orchestrator=self.orchestrator,
            allow_dynamic_deps=self.allow_dynamic_deps,
            smart_merge=self.smart_merge,
            shared_state=self.shared_state,
            budget_tokens=self.budget_tokens,
            goals=self.goals,
            stop=self.stop,
            system_agents=self.system_agents,
        )

    @classmethod
    def from_team_def(cls, team: TeamDef) -> "TeamSchema":
        agents = []
        for a in team.agents:
            agents.append(AgentSchema(
                name=a.name,
                role=a.role,
                task=a.task,
                mode=a.mode,
                model=a.model,
                depends_on=a.depends_on,
                allowed_tools=a.allowed_tools,
                disallowed_tools=a.disallowed_tools,
                effort=a.effort,
                timeout=a.timeout,
                cache_ttl=a.cache_ttl,
                context_mode=a.context_mode,
                max_context_lines=a.max_context_lines,
                review_by=a.review_by,
                max_review_loops=a.max_review_loops,
                review_criteria=a.review_criteria,
                verify_command=a.verify_command,
                max_verify_retries=a.max_verify_retries,
                dynamic=a.dynamic,
                priority=a.priority,
                custom_tools=a.custom_tools,
                validators=a.validators,
                max_validation_retries=a.max_validation_retries,
            ))
        return cls(
            name=team.name,
            task=team.task,
            agents=agents,
            work_dir=team.work_dir,
            strategy=team.strategy,
            orchestrator=team.orchestrator,
            allow_dynamic_deps=team.allow_dynamic_deps,
            smart_merge=team.smart_merge,
            shared_state=team.shared_state,
            budget_tokens=team.budget_tokens,
            goals=team.goals,
            stop=team.stop,
            system_agents=team.system_agents,
        )


class ValidationResponse(BaseModel):
    valid: bool
    waves: Optional[List[List[str]]] = None
    error: Optional[str] = None
