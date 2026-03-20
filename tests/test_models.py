"""Tests for agent and team models."""

import os
import tempfile

import pytest
import yaml

from agent_lab.models import AgentDef, TeamDef, load_team


class TestAgentDef:
    def test_defaults(self):
        agent = AgentDef(name="a", role="test role")
        assert agent.mode == "code"
        assert agent.model == "sonnet"
        assert agent.effort == "high"
        assert agent.timeout == 600
        assert agent.depends_on is None
        assert agent.dynamic is False
        assert agent.priority == "normal"

    def test_system_prompt_code(self):
        agent = AgentDef(name="dev", role="write code")
        prompt = agent.system_prompt
        assert "dev" in prompt
        assert "write code" in prompt
        assert "MUST make actual changes" in prompt

    def test_system_prompt_report(self):
        agent = AgentDef(name="reviewer", role="review code", mode="report")
        prompt = agent.system_prompt
        assert "reviewer" in prompt
        assert "Do NOT modify" in prompt

    def test_effective_tools_code(self):
        agent = AgentDef(name="a", role="r", mode="code")
        tools = agent.effective_tools
        assert "Edit" in tools
        assert "Write" in tools
        assert "Read" in tools

    def test_effective_tools_report(self):
        agent = AgentDef(name="a", role="r", mode="report")
        tools = agent.effective_tools
        assert "Read" in tools
        assert "Edit" not in tools
        assert "Write" not in tools

    def test_effective_tools_override(self):
        agent = AgentDef(name="a", role="r", allowed_tools=["Read", "Bash"])
        assert agent.effective_tools == ["Read", "Bash"]


class TestTeamDef:
    def _make_team(self, agents=None, **kwargs):
        if agents is None:
            agents = [AgentDef(name="a", role="r")]
        return TeamDef(name="t", task="do stuff", agents=agents, **kwargs)

    def test_defaults(self):
        team = self._make_team()
        assert team.strategy == "pipeline"
        assert team.smart_merge is False
        assert team.budget_tokens == 0

    def test_get_agent(self):
        agents = [AgentDef(name="a", role="r"), AgentDef(name="b", role="r2")]
        team = self._make_team(agents=agents)
        assert team.get_agent("a").name == "a"
        assert team.get_agent("b").name == "b"
        assert team.get_agent("nonexistent") is None

    def test_execution_order_no_deps(self):
        agents = [AgentDef(name="a", role="r"), AgentDef(name="b", role="r")]
        team = self._make_team(agents=agents)
        waves = team.execution_order()
        assert len(waves) == 1
        assert len(waves[0]) == 2

    def test_execution_order_with_deps(self):
        agents = [
            AgentDef(name="planner", role="plan"),
            AgentDef(name="dev", role="code", depends_on=["planner"]),
            AgentDef(name="test", role="test", depends_on=["dev"]),
        ]
        team = self._make_team(agents=agents)
        waves = team.execution_order()
        assert len(waves) == 3
        assert waves[0][0].name == "planner"
        assert waves[1][0].name == "dev"
        assert waves[2][0].name == "test"

    def test_execution_order_parallel(self):
        agents = [
            AgentDef(name="planner", role="plan"),
            AgentDef(name="dev-a", role="code", depends_on=["planner"]),
            AgentDef(name="dev-b", role="code", depends_on=["planner"]),
            AgentDef(name="integrator", role="merge", depends_on=["dev-a", "dev-b"]),
        ]
        team = self._make_team(agents=agents)
        waves = team.execution_order()
        assert len(waves) == 3
        wave2_names = sorted(a.name for a in waves[1])
        assert wave2_names == ["dev-a", "dev-b"]

    def test_has_parallel_coders(self):
        agents = [
            AgentDef(name="a", role="r", mode="code"),
            AgentDef(name="b", role="r", mode="code"),
        ]
        team = self._make_team(agents=agents)
        assert team.has_parallel_coders is True

    def test_no_parallel_coders(self):
        agents = [
            AgentDef(name="a", role="r", mode="code"),
            AgentDef(name="b", role="r", mode="code", depends_on=["a"]),
        ]
        team = self._make_team(agents=agents)
        assert team.has_parallel_coders is False

    def test_dynamic_agents_excluded(self):
        agents = [
            AgentDef(name="analyzer", role="analyze"),
            AgentDef(name="fixer", role="fix", dynamic=True, depends_on=["analyzer"]),
        ]
        team = self._make_team(agents=agents, allow_dynamic_deps=True)
        waves = team.execution_order()
        all_names = [a.name for wave in waves for a in wave]
        assert "fixer" not in all_names

    def test_dynamic_agents_included_when_requested(self):
        agents = [
            AgentDef(name="analyzer", role="analyze"),
            AgentDef(name="fixer", role="fix", dynamic=True, depends_on=["analyzer"]),
        ]
        team = self._make_team(agents=agents, allow_dynamic_deps=True)
        waves = team.execution_order(include_dynamic=True)
        all_names = [a.name for wave in waves for a in wave]
        assert "fixer" in all_names


class TestLoadTeam:
    def test_load_basic(self):
        data = {
            "name": "test-team",
            "task": "do something",
            "agents": [
                {"name": "planner", "role": "plan", "mode": "report"},
                {"name": "dev", "role": "code", "depends_on": ["planner"]},
            ],
        }
        with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
            yaml.dump(data, f)
            f.flush()
            team = load_team(f.name)

        os.unlink(f.name)
        assert team.name == "test-team"
        assert len(team.agents) == 2
        assert team.agents[0].mode == "report"
        assert team.agents[1].depends_on == ["planner"]

    def test_load_with_options(self):
        data = {
            "name": "t",
            "task": "do",
            "strategy": "orchestrated",
            "orchestrator": "boss",
            "smart_merge": True,
            "budget_tokens": 50000,
            "agents": [{"name": "boss", "role": "orchestrate"}],
        }
        with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
            yaml.dump(data, f)
            f.flush()
            team = load_team(f.name)

        os.unlink(f.name)
        assert team.strategy == "orchestrated"
        assert team.orchestrator == "boss"
        assert team.smart_merge is True
        assert team.budget_tokens == 50000
