"""Tests for user display name."""

from user_service import get_display_name


def test_valid_name():
    assert get_display_name({"name": "  mario "}) == "Mario"


def test_name_with_spaces():
    assert get_display_name({"name": "  mario rossi  "}) == "Mario Rossi"


def test_none_name():
    assert get_display_name({"name": None}) == "Unknown"


def test_empty_name():
    assert get_display_name({"name": ""}) == "Unknown"


def test_whitespace_only():
    assert get_display_name({"name": "   "}) == "Unknown"
