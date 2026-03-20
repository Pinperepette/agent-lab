"""Tests for app — exercise the import chain."""
import pytest
from app import greet_user, update_user_settings


def test_greet_valid_user():
    assert greet_user(1) == "Hello, Alice Smith!"


def test_greet_none_lastname():
    # User 2 has last_name=None, should handle gracefully
    result = greet_user(2)
    assert "Bob" in result


def test_greet_none_firstname():
    # User 3 has first_name=None, should handle gracefully
    result = greet_user(3)
    assert "Johnson" in result


def test_greet_missing_user():
    assert greet_user(999) == "User not found"


def test_update_settings_simple():
    result = update_user_settings(1, "theme=dark\nlang=en")
    assert result["settings"] == {"theme": "dark", "lang": "en"}


def test_update_settings_with_equals_in_value():
    # Config value contains = sign: "query=SELECT * WHERE id=5"
    result = update_user_settings(1, "query=SELECT * WHERE id=5")
    assert result["settings"]["query"] == "SELECT * WHERE id=5"


def test_update_missing_user():
    result = update_user_settings(999, "theme=dark")
    assert result == {"error": "not found"}
