"""Tests for output validation."""

import pytest

from agent_lab.validation import (
    ValidationResult,
    ValidatorDef,
    build_retry_feedback,
    load_validators_from_list,
    validate_output,
)


class TestLoadValidators:
    def test_string_shorthand(self):
        validators = load_validators_from_list(["not_empty", "has_code"])
        assert len(validators) == 2
        assert validators[0].type == "not_empty"
        assert validators[1].type == "has_code"

    def test_dict_form(self):
        validators = load_validators_from_list([
            {"type": "min_lines", "value": 10},
            {"type": "contains", "value": "def "},
        ])
        assert validators[0].value == 10
        assert validators[1].value == "def "


class TestValidateOutput:
    def test_empty_validators(self):
        result = validate_output("anything", [])
        assert result.valid is True

    def test_not_empty_pass(self):
        result = validate_output("hello", [ValidatorDef(type="not_empty")])
        assert result.valid is True

    def test_not_empty_fail(self):
        result = validate_output("", [ValidatorDef(type="not_empty")])
        assert result.valid is False
        assert len(result.failed_checks) == 1

    def test_min_lines_pass(self):
        output = "\n".join(f"line {i}" for i in range(10))
        result = validate_output(output, [ValidatorDef(type="min_lines", value=5)])
        assert result.valid is True

    def test_min_lines_fail(self):
        result = validate_output("one line", [ValidatorDef(type="min_lines", value=5)])
        assert result.valid is False

    def test_contains_pass(self):
        result = validate_output("def foo():", [ValidatorDef(type="contains", value="def ")])
        assert result.valid is True

    def test_contains_fail(self):
        result = validate_output("no functions here", [ValidatorDef(type="contains", value="def ")])
        assert result.valid is False

    def test_contains_list(self):
        result = validate_output(
            "has def and class",
            [ValidatorDef(type="contains", value=["def", "class"])],
        )
        assert result.valid is True

    def test_not_contains_pass(self):
        result = validate_output("clean output", [ValidatorDef(type="not_contains", value="ERROR")])
        assert result.valid is True

    def test_not_contains_fail(self):
        result = validate_output("has ERROR here", [ValidatorDef(type="not_contains", value="ERROR")])
        assert result.valid is False

    def test_json_in_code_block(self):
        output = 'text\n```json\n{"key": "value"}\n```\nmore'
        result = validate_output(output, [ValidatorDef(type="json")])
        assert result.valid is True

    def test_json_raw(self):
        result = validate_output('{"a": 1}', [ValidatorDef(type="json")])
        assert result.valid is True

    def test_json_fail(self):
        result = validate_output("not json at all", [ValidatorDef(type="json")])
        assert result.valid is False

    def test_no_errors_pass(self):
        result = validate_output("all good", [ValidatorDef(type="no_errors")])
        assert result.valid is True

    def test_no_errors_fail(self):
        result = validate_output(
            "Traceback (most recent call last):\n  File ...",
            [ValidatorDef(type="no_errors")],
        )
        assert result.valid is False

    def test_regex_pass(self):
        result = validate_output("version 1.2.3", [ValidatorDef(type="regex", value=r"\d+\.\d+\.\d+")])
        assert result.valid is True

    def test_regex_fail(self):
        result = validate_output("no version", [ValidatorDef(type="regex", value=r"\d+\.\d+\.\d+")])
        assert result.valid is False

    def test_has_code_pass(self):
        result = validate_output("```python\nprint('hi')\n```", [ValidatorDef(type="has_code")])
        assert result.valid is True

    def test_has_code_indented(self):
        result = validate_output("    indented code line", [ValidatorDef(type="has_code")])
        assert result.valid is True

    def test_has_code_fail(self):
        result = validate_output("just plain text", [ValidatorDef(type="has_code")])
        assert result.valid is False

    def test_multiple_validators(self):
        result = validate_output("short", [
            ValidatorDef(type="not_empty"),
            ValidatorDef(type="min_lines", value=10),
        ])
        assert result.valid is False
        assert len(result.failed_checks) == 1  # not_empty passes, min_lines fails

    def test_unknown_validator_ignored(self):
        result = validate_output("text", [ValidatorDef(type="nonexistent_type")])
        assert result.valid is True


class TestBuildRetryFeedback:
    def test_feedback_contains_checks(self):
        vr = ValidationResult(valid=False, reason="fail", failed_checks=["[not_empty] Output is empty"])
        feedback = build_retry_feedback("", vr)
        assert "FAILED validation" in feedback
        assert "not_empty" in feedback
