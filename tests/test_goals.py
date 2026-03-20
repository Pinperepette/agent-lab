"""Tests for goals and stop conditions."""

import time

import pytest

from agent_lab.goals import (
    GoalDef,
    StopCondition,
    check_stop,
    evaluate_goals,
    format_goals_status,
    load_goals,
    load_stop_condition,
)


class TestLoadGoals:
    def test_from_dicts(self):
        goals = load_goals([
            {"type": "state_equals", "key": "done", "value": True},
            {"type": "state_empty", "key": "issues"},
        ])
        assert len(goals) == 2
        assert goals[0].type == "state_equals"
        assert goals[0].key == "done"

    def test_from_strings(self):
        goals = load_goals(["all_agents_passed"])
        assert goals[0].type == "all_agents_passed"


class TestLoadStopCondition:
    def test_defaults(self):
        stop = load_stop_condition({})
        assert stop.max_iterations == 10
        assert stop.max_duration == 600
        assert stop.max_consecutive_failures == 3

    def test_custom(self):
        stop = load_stop_condition({"max_iterations": 5, "max_duration": 300})
        assert stop.max_iterations == 5
        assert stop.max_duration == 300


class TestEvaluateGoals:
    def test_no_goals(self):
        result = evaluate_goals([], {})
        assert result.all_met is True

    def test_state_equals_met(self):
        goals = [GoalDef(type="state_equals", key="done", value=True)]
        result = evaluate_goals(goals, {"done": True})
        assert result.all_met is True

    def test_state_equals_not_met(self):
        goals = [GoalDef(type="state_equals", key="done", value=True)]
        result = evaluate_goals(goals, {"done": False})
        assert result.all_met is False

    def test_state_empty(self):
        goals = [GoalDef(type="state_empty", key="issues")]
        assert evaluate_goals(goals, {"issues": []}).all_met is True
        assert evaluate_goals(goals, {"issues": ["bug"]}).all_met is False

    def test_state_not_empty(self):
        goals = [GoalDef(type="state_not_empty", key="plan")]
        assert evaluate_goals(goals, {"plan": {"step": 1}}).all_met is True
        assert evaluate_goals(goals, {"plan": {}}).all_met is False

    def test_dot_notation(self):
        goals = [GoalDef(type="state_equals", key="plan.status", value="done")]
        state = {"plan": {"status": "done"}}
        assert evaluate_goals(goals, state).all_met is True

    def test_multiple_goals_partial(self):
        goals = [
            GoalDef(type="state_equals", key="a", value=1),
            GoalDef(type="state_equals", key="b", value=2),
        ]
        result = evaluate_goals(goals, {"a": 1, "b": 99})
        assert result.all_met is False
        met_count = sum(1 for r in result.results if r["met"])
        assert met_count == 1

    def test_unknown_goal_type(self):
        goals = [GoalDef(type="nonexistent")]
        result = evaluate_goals(goals, {})
        assert result.all_met is False


class TestCheckStop:
    def test_no_stop(self):
        stop = StopCondition(max_iterations=10, max_duration=600)
        assert check_stop(stop, 0, time.time(), 0) is None

    def test_max_iterations(self):
        stop = StopCondition(max_iterations=5)
        reason = check_stop(stop, 5, time.time(), 0)
        assert reason is not None
        assert "iterations" in reason

    def test_max_duration(self):
        stop = StopCondition(max_duration=1)
        reason = check_stop(stop, 0, time.time() - 10, 0)
        assert reason is not None
        assert "duration" in reason

    def test_consecutive_failures(self):
        stop = StopCondition(max_consecutive_failures=3)
        reason = check_stop(stop, 0, time.time(), 3)
        assert reason is not None
        assert "failures" in reason


class TestFormatGoalsStatus:
    def test_format(self):
        from agent_lab.goals import GoalResult
        result = GoalResult(
            all_met=False,
            results=[
                {"type": "state_equals", "key": "done", "met": True, "reason": "done == True"},
                {"type": "state_empty", "key": "issues", "met": False, "reason": "has 2 items"},
            ],
        )
        output = format_goals_status(result)
        assert "[+]" in output
        assert "[-]" in output
