"""Semantic output validation and smart retry.

Validates agent output beyond exit codes: checks for useful content,
expected formats, and semantic quality. Triggers retry with feedback
when validation fails.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


@dataclass
class ValidationResult:
    """Result of validating agent output."""
    valid: bool
    reason: str = ""
    failed_checks: List[str] = field(default_factory=list)


@dataclass
class ValidatorDef:
    """A validation rule for agent output."""
    type: str  # "not_empty", "contains", "json", "no_errors", "min_lines", "regex", "custom"
    value: Any = None  # Parameter for the validator
    message: str = ""  # Custom failure message


def load_validators_from_list(validators_data: List[Dict[str, Any]]) -> List[ValidatorDef]:
    """Load validator definitions from YAML list."""
    validators = []
    for v in validators_data:
        if isinstance(v, str):
            # Shorthand: just the type name
            validators.append(ValidatorDef(type=v))
        elif isinstance(v, dict):
            validators.append(ValidatorDef(
                type=v.get("type", "not_empty"),
                value=v.get("value"),
                message=v.get("message", ""),
            ))
    return validators


def validate_output(output: str, validators: List[ValidatorDef]) -> ValidationResult:
    """Run all validators against agent output.

    Returns ValidationResult with all failed checks.
    """
    if not validators:
        return ValidationResult(valid=True)

    failed = []
    for v in validators:
        check_fn = _VALIDATORS.get(v.type)
        if check_fn is None:
            continue
        ok, reason = check_fn(output, v.value)
        if not ok:
            msg = v.message or reason
            failed.append(f"[{v.type}] {msg}")

    if failed:
        return ValidationResult(
            valid=False,
            reason="; ".join(failed),
            failed_checks=failed,
        )
    return ValidationResult(valid=True)


def build_retry_feedback(output: str, validation: ValidationResult) -> str:
    """Build feedback prompt for a retry after validation failure."""
    return (
        "Your previous output FAILED validation checks:\n"
        + "\n".join(f"  - {c}" for c in validation.failed_checks)
        + "\n\nPlease fix these issues and try again. "
        "Make sure your output meets all requirements."
    )


# ─── Built-in validators ───

def _check_not_empty(output: str, value: Any) -> tuple:
    if not output or not output.strip():
        return False, "Output is empty"
    return True, ""


def _check_min_lines(output: str, value: Any) -> tuple:
    min_lines = int(value) if value else 5
    lines = [l for l in output.split("\n") if l.strip()]
    if len(lines) < min_lines:
        return False, f"Output has {len(lines)} non-empty lines, minimum is {min_lines}"
    return True, ""


def _check_contains(output: str, value: Any) -> tuple:
    if not value:
        return True, ""
    keywords = value if isinstance(value, list) else [value]
    missing = [kw for kw in keywords if kw.lower() not in output.lower()]
    if missing:
        return False, f"Output missing required content: {', '.join(missing)}"
    return True, ""


def _check_not_contains(output: str, value: Any) -> tuple:
    if not value:
        return True, ""
    keywords = value if isinstance(value, list) else [value]
    found = [kw for kw in keywords if kw.lower() in output.lower()]
    if found:
        return False, f"Output contains forbidden content: {', '.join(found)}"
    return True, ""


def _check_json(output: str, value: Any) -> tuple:
    """Check that output contains valid JSON (anywhere in the output)."""
    # Try the whole output first
    try:
        json.loads(output.strip())
        return True, ""
    except json.JSONDecodeError:
        pass

    # Try to find JSON in code blocks
    json_pattern = r'```(?:json)?\s*\n(.*?)```'
    matches = re.findall(json_pattern, output, re.DOTALL)
    for match in matches:
        try:
            json.loads(match.strip())
            return True, ""
        except json.JSONDecodeError:
            continue

    return False, "No valid JSON found in output"


def _check_no_errors(output: str, value: Any) -> tuple:
    """Check that output doesn't contain error indicators."""
    error_patterns = [
        r'\[ERROR\]',
        r'Traceback \(most recent call last\)',
        r'SyntaxError:',
        r'NameError:',
        r'TypeError:',
        r'ImportError:',
        r'ModuleNotFoundError:',
        r'FileNotFoundError:',
    ]
    for pattern in error_patterns:
        if re.search(pattern, output):
            match = re.search(pattern, output)
            return False, f"Output contains error: {match.group(0)}"
    return True, ""


def _check_regex(output: str, value: Any) -> tuple:
    """Check that output matches a regex pattern."""
    if not value:
        return True, ""
    try:
        if re.search(value, output, re.MULTILINE):
            return True, ""
        return False, f"Output does not match pattern: {value}"
    except re.error as e:
        return False, f"Invalid regex pattern: {e}"


def _check_has_code(output: str, value: Any) -> tuple:
    """Check that output contains code blocks."""
    if "```" in output:
        return True, ""
    # Check for indented code blocks (4+ spaces)
    for line in output.split("\n"):
        if line.startswith("    ") and line.strip():
            return True, ""
    return False, "Output does not contain any code blocks"


# Validator registry
_VALIDATORS: Dict[str, Callable] = {
    "not_empty": _check_not_empty,
    "min_lines": _check_min_lines,
    "contains": _check_contains,
    "not_contains": _check_not_contains,
    "json": _check_json,
    "no_errors": _check_no_errors,
    "regex": _check_regex,
    "has_code": _check_has_code,
}
