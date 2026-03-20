"""Tests for scheduler, budget tracking, and priority."""

import pytest

from agent_lab.models import AgentDef, TeamDef
from agent_lab.scheduler import (
    BudgetTracker,
    estimate_agent_tokens,
    get_agent_priority,
    sort_wave_by_priority,
    suggest_model_for_budget,
)


class TestBudgetTracker:
    def test_unlimited_budget(self):
        bt = BudgetTracker(budget_tokens=0)
        assert bt.over_budget is False
        bt.record(999999)
        assert bt.over_budget is False

    def test_budget_tracking(self):
        bt = BudgetTracker(budget_tokens=1000)
        bt.record(400, "sonnet")
        assert bt.used_tokens == 400
        assert bt.remaining == 600
        assert bt.over_budget is False

    def test_over_budget(self):
        bt = BudgetTracker(budget_tokens=100)
        bt.record(100, "sonnet")
        assert bt.over_budget is True
        assert bt.remaining == 0

    def test_can_afford(self):
        bt = BudgetTracker(budget_tokens=1000)
        bt.record(800)
        assert bt.can_afford(200) is True
        assert bt.can_afford(201) is False

    def test_cost_tracking(self):
        bt = BudgetTracker(budget_tokens=10000)
        bt.record(1000, "haiku")   # 1 * 1 = 1
        bt.record(1000, "sonnet")  # 1 * 5 = 5
        bt.record(1000, "opus")    # 1 * 25 = 25
        assert bt.cost_units == 31.0

    def test_summary(self):
        bt = BudgetTracker(budget_tokens=1000)
        bt.record(500, "sonnet")
        s = bt.summary()
        assert s["budget_tokens"] == 1000
        assert s["used_tokens"] == 500
        assert s["remaining_tokens"] == 500
        assert s["over_budget"] is False


class TestSortWaveByPriority:
    def test_sorts_by_priority(self):
        agents = [
            AgentDef(name="low", role="r", priority="low"),
            AgentDef(name="critical", role="r", priority="critical"),
            AgentDef(name="normal", role="r", priority="normal"),
        ]
        sorted_agents = sort_wave_by_priority(agents)
        assert sorted_agents[0].name == "critical"
        assert sorted_agents[-1].name == "low"

    def test_same_priority_cheaper_first(self):
        agents = [
            AgentDef(name="opus", role="r", model="opus"),
            AgentDef(name="haiku", role="r", model="haiku"),
        ]
        sorted_agents = sort_wave_by_priority(agents)
        assert sorted_agents[0].name == "haiku"


class TestEstimateTokens:
    def test_code_agent(self):
        agent = AgentDef(name="a", role="r", mode="code", effort="high")
        tokens = estimate_agent_tokens(agent)
        assert tokens > 0

    def test_report_less_than_code(self):
        code = estimate_agent_tokens(AgentDef(name="a", role="r", mode="code", effort="high"))
        report = estimate_agent_tokens(AgentDef(name="b", role="r", mode="report", effort="high"))
        assert report < code


class TestSuggestModel:
    def test_no_budget(self):
        agent = AgentDef(name="a", role="r", model="opus")
        bt = BudgetTracker(budget_tokens=0)
        assert suggest_model_for_budget(agent, bt) == "opus"

    def test_plenty_of_budget(self):
        agent = AgentDef(name="a", role="r", model="opus")
        bt = BudgetTracker(budget_tokens=100000)
        assert suggest_model_for_budget(agent, bt) == "opus"

    def test_low_budget_downgrades_opus(self):
        agent = AgentDef(name="a", role="r", model="opus")
        bt = BudgetTracker(budget_tokens=1000)
        bt.record(800)  # 20% remaining
        result = suggest_model_for_budget(agent, bt)
        assert result in ("sonnet", "haiku")
