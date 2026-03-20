"""Tests for shared state management."""

import pytest

from agent_lab.state import (
    apply_patch,
    create_initial_state,
    extract_state_patch,
    format_state_for_prompt,
)


class TestCreateInitialState:
    def test_default(self):
        state = create_initial_state()
        assert "plan" in state
        assert "files_modified" in state
        assert state["tests_passed"] is None

    def test_custom_schema(self):
        schema = {"status": "pending", "items": []}
        state = create_initial_state(schema)
        assert state == {"status": "pending", "items": []}

    def test_returns_copy(self):
        schema = {"data": [1, 2]}
        s1 = create_initial_state(schema)
        s2 = create_initial_state(schema)
        s1["data"].append(3)
        assert len(s2["data"]) == 2


class TestExtractStatePatch:
    def test_single_patch(self):
        output = 'Some text\n```agent-lab-state\n{"tests_passed": true}\n```\nMore text'
        patch = extract_state_patch(output)
        assert patch == {"tests_passed": True}

    def test_multiple_patches_merged(self):
        output = (
            '```agent-lab-state\n{"a": 1}\n```\n'
            'middle\n'
            '```agent-lab-state\n{"b": 2}\n```'
        )
        patch = extract_state_patch(output)
        assert patch == {"a": 1, "b": 2}

    def test_no_patch(self):
        assert extract_state_patch("just plain text") is None

    def test_invalid_json_skipped(self):
        output = '```agent-lab-state\nnot json\n```'
        assert extract_state_patch(output) is None

    def test_partial_invalid(self):
        output = (
            '```agent-lab-state\nnot json\n```\n'
            '```agent-lab-state\n{"ok": true}\n```'
        )
        patch = extract_state_patch(output)
        assert patch == {"ok": True}


class TestApplyPatch:
    def test_scalar_replace(self):
        state = {"a": 1, "b": 2}
        result = apply_patch(state, {"a": 10})
        assert result["a"] == 10
        assert result["b"] == 2

    def test_dict_merge(self):
        state = {"plan": {"step1": "done", "step2": "pending"}}
        result = apply_patch(state, {"plan": {"step2": "done"}})
        assert result["plan"]["step1"] == "done"
        assert result["plan"]["step2"] == "done"

    def test_list_replace(self):
        state = {"items": [1, 2]}
        result = apply_patch(state, {"items": [3, 4, 5]})
        assert result["items"] == [3, 4, 5]

    def test_new_key(self):
        state = {"a": 1}
        result = apply_patch(state, {"b": 2})
        assert result == {"a": 1, "b": 2}

    def test_original_unchanged(self):
        state = {"a": 1}
        apply_patch(state, {"a": 2})
        assert state["a"] == 1


class TestFormatStateForPrompt:
    def test_contains_state(self):
        state = {"key": "value"}
        output = format_state_for_prompt(state)
        assert "Shared State" in output
        assert '"key": "value"' in output
        assert "agent-lab-state" in output
