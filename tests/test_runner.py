"""Tests for runner helpers (no subprocess calls)."""

import pytest

from agent_lab.models import AgentDef
from agent_lab.runner import (
    _parse_review_verdict,
    _sanitize_branch_name,
    build_claude_command,
    build_prompt,
)


class TestSanitizeBranchName:
    def test_clean_name(self):
        assert _sanitize_branch_name("agent-lab/team/dev") == "agent-lab/team/dev"

    def test_spaces(self):
        assert _sanitize_branch_name("my branch name") == "my_branch_name"

    def test_special_chars(self):
        result = _sanitize_branch_name("feat@branch#1!")
        assert "@" not in result
        assert "#" not in result
        assert "!" not in result


class TestBuildPrompt:
    def test_basic(self):
        agent = AgentDef(name="dev", role="developer", mode="code")
        prompt = build_prompt("build a feature", agent)
        assert "build a feature" in prompt
        assert "Instructions" in prompt

    def test_with_context(self):
        agent = AgentDef(name="dev", role="developer", mode="code")
        prompt = build_prompt("task", agent, context={"planner": "the plan"})
        assert "planner" in prompt
        assert "the plan" in prompt

    def test_report_mode_no_instructions(self):
        agent = AgentDef(name="r", role="reviewer", mode="report")
        prompt = build_prompt("review", agent)
        assert "must make actual code changes" not in prompt.lower()

    def test_agent_specific_task(self):
        agent = AgentDef(name="a", role="r", task="my specific task")
        prompt = build_prompt("global task", agent)
        assert "my specific task" in prompt
        assert "global task" not in prompt

    def test_with_shared_state(self):
        agent = AgentDef(name="a", role="r")
        prompt = build_prompt("task", agent, shared_state={"key": "val"})
        assert "Shared State" in prompt
        assert "key" in prompt


class TestBuildClaudeCommand:
    def test_basic_command(self):
        agent = AgentDef(name="dev", role="r", model="sonnet", effort="high")
        cmd = build_claude_command(agent, "prompt")
        assert "claude" in cmd
        assert "--print" in cmd
        assert "--model" in cmd
        assert "sonnet" in cmd[cmd.index("--model") + 1]

    def test_permission_mode(self):
        agent = AgentDef(name="a", role="r")
        cmd = build_claude_command(agent, "p", permission_mode="auto")
        assert "auto" in cmd

    def test_allowed_tools(self):
        agent = AgentDef(name="a", role="r", mode="code")
        cmd = build_claude_command(agent, "p")
        assert "--allowed-tools" in cmd

    def test_disallowed_tools(self):
        agent = AgentDef(name="a", role="r", disallowed_tools=["Bash"])
        cmd = build_claude_command(agent, "p")
        assert "--disallowed-tools" in cmd


class TestParseReviewVerdict:
    def test_approve(self):
        assert _parse_review_verdict("APPROVE - looks good") == "PASS"

    def test_lgtm(self):
        assert _parse_review_verdict("LGTM, nice work") == "PASS"

    def test_reject(self):
        assert _parse_review_verdict("REJECT - needs changes") == "FAIL"

    def test_fail(self):
        assert _parse_review_verdict("FAIL: missing tests") == "FAIL"

    def test_default_pass(self):
        assert _parse_review_verdict("some neutral text") == "PASS"

    def test_case_insensitive(self):
        assert _parse_review_verdict("approve") == "PASS"
        assert _parse_review_verdict("Rejected") == "FAIL"
