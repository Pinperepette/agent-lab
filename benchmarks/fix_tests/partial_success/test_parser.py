"""Tests for parser — 6 failures at different difficulty levels."""

from parser import parse_line, parse_data, get_field, summarize


# ─── Easy (baseline usually gets these) ───

def test_parse_line_strips_whitespace():
    """BUG 1: fields should be stripped."""
    assert parse_line("a, b, c") == ["a", "b", "c"]


def test_parse_data_skips_empty_lines():
    """BUG 2: empty lines should be skipped."""
    text = "name,age\nAlice,30\n\nBob,25\n"
    data = parse_data(text)
    assert len(data) == 2
    assert data[0]["name"] == "Alice"
    assert data[1]["name"] == "Bob"


# ─── Medium (baseline sometimes misses) ───

def test_parse_line_handles_quoted_commas():
    """BUG 3: quoted fields with commas should stay together."""
    result = parse_line('name,"city, state",age')
    assert result == ["name", "city, state", "age"]


def test_get_field_strips_header_whitespace():
    """BUG 4: field lookup should work even if headers have spaces."""
    row = {" name ": "Alice", " age ": "30"}
    assert get_field(row, "name") == "Alice"
    assert get_field(row, "age") == "30"


# ─── Edge cases (baseline almost never gets these) ───

def test_summarize_converts_strings():
    """BUG 5: string values should be converted to numbers."""
    data = [{"score": "85"}, {"score": "90"}, {"score": "75"}]
    result = summarize(data, "score")
    assert result["sum"] == 250
    assert result["avg"] == 250 / 3
    assert result["count"] == 3


def test_summarize_handles_missing_fields():
    """BUG 6: rows missing the field should be skipped, not crash."""
    data = [{"score": "85"}, {"name": "Bob"}, {"score": "75"}]
    result = summarize(data, "score")
    assert result["sum"] == 160
    assert result["count"] == 2
"""
