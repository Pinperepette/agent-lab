"""Tests for the task adapter system."""

import tempfile
from pathlib import Path

import pytest

from agent_lab.adapters import (
    CodeAdapter, WebAdapter, DataAdapter, ContentAdapter,
    get_adapter, register_adapter, TaskAdapter,
)
from agent_lab.project import Task


# ─── CodeAdapter ───


def test_code_adapter_classify():
    adapter = CodeAdapter()
    assert adapter.classify_criterion("pytest tests/ passes") == "automated"
    assert adapter.classify_criterion("python -m myapp") == "automated"
    assert adapter.classify_criterion("file src/auth.py exists") == "automated"
    assert adapter.classify_criterion("POST /users returns 400") == "behavioral"
    assert adapter.classify_criterion("code is clean") == "behavioral"


def test_code_adapter_validate_file_check():
    adapter = CodeAdapter()
    with tempfile.TemporaryDirectory() as tmpdir:
        (Path(tmpdir) / "exists.py").write_text("# code")

        signals, failures = adapter.validate(
            ["file exists.py exists"],
            {},
            tmpdir,
        )
        assert signals.get("criteria:file exists.py exists") is True
        assert len(failures) == 0


def test_code_adapter_validate_state_signals():
    adapter = CodeAdapter()
    signals, failures = adapter.validate(
        [],
        {"tests_passed": False},
        ".",
    )
    assert signals["tests_passed"] is False
    assert any("Tests" in f for f in failures)


def test_code_adapter_verify_command():
    adapter = CodeAdapter()
    cmd = adapter.get_verify_command([
        "POST /users returns 400",
        "pytest tests/test_api.py passes",
        "file exists",
    ])
    assert cmd == "pytest tests/test_api.py"


def test_code_adapter_extract_signals():
    adapter = CodeAdapter()
    signals = adapter.extract_signals("10 passed, 0 failed")
    assert signals.get("tests_likely_passed") is True

    signals = adapter.extract_signals("3 failed, 7 passed")
    assert signals.get("tests_likely_passed") is False


# ─── WebAdapter ───


def test_web_adapter_classify():
    adapter = WebAdapter()
    assert adapter.classify_criterion("POST /users with invalid email returns 400") == "behavioral"
    assert adapter.classify_criterion("GET /health returns 200") == "behavioral"
    assert adapter.classify_criterion("code is clean") == "unknown"


def test_web_adapter_parse_http():
    adapter = WebAdapter()
    result = adapter._parse_http_criterion("POST /users with invalid email returns 400")
    assert result == ("POST", "/users", 400)

    result = adapter._parse_http_criterion("GET /health returns 200")
    assert result == ("GET", "/health", 200)

    result = adapter._parse_http_criterion("code is clean")
    assert result is None


def test_web_adapter_extract_signals():
    adapter = WebAdapter()
    signals = adapter.extract_signals("Response status_code: 200\nstatus_code: 400")
    assert signals.get("http_status_codes") == [200, 400]


# ─── DataAdapter ───


def test_data_adapter_classify():
    adapter = DataAdapter()
    assert adapter.classify_criterion("dataframe has 100 rows") == "automated"
    assert adapter.classify_criterion("accuracy above 0.95") == "behavioral"
    assert adapter.classify_criterion("code is clean") == "unknown"


def test_data_adapter_validate_file():
    adapter = DataAdapter()
    with tempfile.TemporaryDirectory() as tmpdir:
        (Path(tmpdir) / "output.csv").write_text("a,b\n1,2\n")

        signals, failures = adapter.validate(
            ["output file output.csv exists"],
            {},
            tmpdir,
        )
        assert any(v is True for v in signals.values())


# ─── ContentAdapter ───


def test_content_adapter_classify():
    adapter = ContentAdapter()
    assert adapter.classify_criterion("file README.md has at least 50 lines") == "automated"
    assert adapter.classify_criterion("clear and concise") == "behavioral"


def test_content_adapter_validate_line_count():
    adapter = ContentAdapter()
    with tempfile.TemporaryDirectory() as tmpdir:
        readme = Path(tmpdir) / "README.md"
        readme.write_text("\n".join([f"Line {i}" for i in range(60)]))

        signals, failures = adapter.validate(
            ["file README.md has at least 50 lines"],
            {},
            tmpdir,
        )
        assert any(v is True for v in signals.values())
        assert len(failures) == 0


def test_content_adapter_validate_contains():
    adapter = ContentAdapter()
    with tempfile.TemporaryDirectory() as tmpdir:
        readme = Path(tmpdir) / "README.md"
        readme.write_text("# My Project\n\n## Installation\n\nRun pip install\n")

        signals, failures = adapter.validate(
            ["file README.md contains 'Installation'"],
            {},
            tmpdir,
        )
        assert any(v is True for v in signals.values())


def test_content_adapter_validate_missing_content():
    adapter = ContentAdapter()
    with tempfile.TemporaryDirectory() as tmpdir:
        readme = Path(tmpdir) / "README.md"
        readme.write_text("# Empty Project\n")

        signals, failures = adapter.validate(
            ["file README.md contains 'Installation'"],
            {},
            tmpdir,
        )
        assert any(v is False for v in signals.values())
        assert len(failures) == 1


# ─── Auto-detection ───


def test_get_adapter_code_default():
    task = Task(id="t", title="Fix tests", description="Run pytest")
    adapter = get_adapter(task)
    assert adapter.name == "code"


def test_get_adapter_web():
    task = Task(
        id="t", title="Add endpoint",
        description="Create POST /users endpoint",
        acceptance_criteria=["POST /users returns 201"],
    )
    adapter = get_adapter(task)
    assert adapter.name == "web"


def test_get_adapter_data():
    task = Task(
        id="t", title="Process data",
        description="Build ETL pipeline for CSV files",
        acceptance_criteria=["output dataframe has 1000 rows"],
    )
    adapter = get_adapter(task)
    assert adapter.name == "data"


def test_get_adapter_content():
    task = Task(
        id="t", title="Write docs",
        description="Create documentation for the API",
        acceptance_criteria=["README has at least 100 lines"],
    )
    adapter = get_adapter(task)
    assert adapter.name == "content"


def test_get_adapter_by_name():
    assert get_adapter("code").name == "code"
    assert get_adapter("web").name == "web"
    assert get_adapter("data").name == "data"
    assert get_adapter("unknown").name == "code"  # fallback


# ─── Custom adapter registration ───


def test_register_custom_adapter():
    class CustomAdapter(TaskAdapter):
        name = "custom"

        def validate(self, criteria, final_state, work_dir):
            return {"custom": True}, []

        def classify_criterion(self, criterion):
            return "automated"

    register_adapter("custom", CustomAdapter)
    adapter = get_adapter("custom")
    assert adapter.name == "custom"

    signals, failures = adapter.validate([], {}, ".")
    assert signals["custom"] is True
