"""Smart scheduler with priority, cost estimation, and budget tracking.

Sorts agents within waves by priority, estimates token costs per model,
and enforces global budget limits.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .models import AgentDef, TeamDef


# Estimated cost per 1K output tokens (relative units, not real prices)
MODEL_COSTS = {
    "haiku": 1,
    "sonnet": 5,
    "opus": 25,
}

# Priority levels (higher = runs first within a wave)
PRIORITY_MAP = {
    "critical": 4,
    "high": 3,
    "normal": 2,
    "low": 1,
}


@dataclass
class BudgetTracker:
    """Tracks token usage and enforces budget limits."""
    budget_tokens: int = 0  # 0 = unlimited
    used_tokens: int = 0
    cost_units: float = 0.0

    @property
    def remaining(self) -> int:
        if self.budget_tokens <= 0:
            return float('inf')
        return max(0, self.budget_tokens - self.used_tokens)

    @property
    def over_budget(self) -> bool:
        if self.budget_tokens <= 0:
            return False
        return self.used_tokens >= self.budget_tokens

    def record(self, tokens: int, model: str = "sonnet"):
        """Record token usage."""
        self.used_tokens += tokens
        cost_per_k = MODEL_COSTS.get(model, 5)
        self.cost_units += (tokens / 1000) * cost_per_k

    def can_afford(self, estimated_tokens: int) -> bool:
        """Check if we can afford an estimated token cost."""
        if self.budget_tokens <= 0:
            return True
        return (self.used_tokens + estimated_tokens) <= self.budget_tokens

    def summary(self) -> Dict:
        return {
            "budget_tokens": self.budget_tokens,
            "used_tokens": self.used_tokens,
            "remaining_tokens": self.remaining if self.budget_tokens > 0 else None,
            "cost_units": round(self.cost_units, 2),
            "over_budget": self.over_budget,
        }


def estimate_agent_tokens(agent: AgentDef) -> int:
    """Rough estimate of tokens an agent will produce.

    Based on mode, effort, and timeout.
    """
    base = {
        "code": 2000,
        "report": 1000,
    }.get(agent.mode, 1500)

    effort_mult = {
        "low": 0.5,
        "medium": 1.0,
        "high": 1.5,
        "max": 2.5,
    }.get(agent.effort, 1.5)

    return int(base * effort_mult)


def sort_wave_by_priority(wave: List[AgentDef]) -> List[AgentDef]:
    """Sort agents within a wave by priority (highest first).

    If priorities are equal, cheaper models go first to fail fast.
    """
    def sort_key(agent: AgentDef):
        pri = PRIORITY_MAP.get(agent.priority, 2) if hasattr(agent, 'priority') else 2
        cost = MODEL_COSTS.get(agent.model, 5)
        return (-pri, cost)  # Negative priority for descending, cost ascending

    return sorted(wave, key=sort_key)


def get_agent_priority(agent: AgentDef) -> int:
    """Get the numeric priority for an agent."""
    pri_str = getattr(agent, 'priority', 'normal')
    return PRIORITY_MAP.get(pri_str, 2)


def suggest_model_for_budget(
    agent: AgentDef,
    budget: BudgetTracker,
) -> str:
    """Suggest a cheaper model if budget is running low."""
    if budget.budget_tokens <= 0:
        return agent.model  # No budget limit

    remaining_pct = budget.remaining / budget.budget_tokens if budget.budget_tokens > 0 else 1.0
    estimated = estimate_agent_tokens(agent)

    # If less than 30% budget remaining, suggest downgrade
    if remaining_pct < 0.3 and agent.model == "opus":
        return "sonnet"
    if remaining_pct < 0.15 and agent.model in ("opus", "sonnet"):
        return "haiku"

    # If this single agent would consume >50% of remaining budget
    if not budget.can_afford(estimated * 2):
        if agent.model == "opus":
            return "sonnet"
        if agent.model == "sonnet":
            return "haiku"

    return agent.model


def compute_schedule(
    team: TeamDef,
    budget_tokens: int = 0,
) -> Tuple[List[List[AgentDef]], BudgetTracker]:
    """Compute an optimized execution schedule.

    Returns (waves, budget_tracker).
    Waves are sorted by priority within each wave.
    """
    budget = BudgetTracker(budget_tokens=budget_tokens)
    waves = team.execution_order()

    # Sort each wave by priority
    sorted_waves = [sort_wave_by_priority(wave) for wave in waves]

    return sorted_waves, budget
