"""Tests for memory/context compression."""

import pytest

from agent_lab.memory import (
    build_context_from_deps,
    compress_context,
)


class TestCompressContext:
    def test_full_short_output(self):
        text = "short output"
        result = compress_context(text, max_lines=500, mode="full")
        assert result == text

    def test_full_truncates(self):
        lines = [f"line {i}" for i in range(100)]
        text = "\n".join(lines)
        result = compress_context(text, max_lines=10, mode="full")
        assert "truncated" in result
        assert "line 0" in result

    def test_summary_extracts_headers(self):
        text = "# Header\nsome text\n## Sub\nmore text\n- **bold item**\nplain"
        result = compress_context(text, max_lines=500, mode="summary")
        assert "# Header" in result
        assert "## Sub" in result

    def test_summary_extracts_code_blocks(self):
        text = "text\n```python\nprint('hi')\n```\nmore text"
        result = compress_context(text, max_lines=500, mode="summary")
        assert "print('hi')" in result

    def test_relevant_filters_by_keywords(self):
        text = "intro paragraph\n\nsecurity issues found\n\nperformance is fine\n\nconclusion"
        result = compress_context(text, max_lines=500, mode="relevant", role_keywords=["security"])
        assert "security" in result
        assert "intro" in result  # first paragraph always included

    def test_relevant_no_keywords_falls_back(self):
        text = "some output"
        result = compress_context(text, max_lines=500, mode="relevant", role_keywords=[])
        assert "some output" in result

    def test_unknown_mode_falls_back_to_full(self):
        result = compress_context("text", max_lines=500, mode="unknown")
        assert result == "text"


class TestBuildContextFromDeps:
    def test_empty_context(self):
        result = build_context_from_deps({})
        assert result == ""

    def test_single_dep(self):
        result = build_context_from_deps({"planner": "the plan is ready"})
        assert "Context from other agents" in result
        assert "planner" in result
        assert "the plan is ready" in result

    def test_multiple_deps(self):
        result = build_context_from_deps({
            "agent-a": "output a",
            "agent-b": "output b",
        })
        assert "agent-a" in result
        assert "agent-b" in result
