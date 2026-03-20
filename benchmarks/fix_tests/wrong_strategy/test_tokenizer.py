"""Tests for tokenizer — naive regex fix breaks edge cases."""

import pytest
from tokenizer import tokenize, evaluate, format_result


# ─── Tokenizer tests ───

def test_tokenize_simple():
    assert tokenize("1+2") == ["1", "+", "2"]


def test_tokenize_multi_digit():
    """This is the key bug — must handle multi-digit numbers."""
    assert tokenize("12+3") == ["12", "+", "3"]


def test_tokenize_spaces():
    assert tokenize("1 + 2") == ["1", "+", "2"]


def test_tokenize_complex():
    assert tokenize("100+200-50") == ["100", "+", "200", "-", "50"]


def test_tokenize_negative_start():
    """Negative number at start — naive regex often breaks this."""
    assert tokenize("-5+3") == ["-5", "+", "3"]


def test_tokenize_large_numbers():
    assert tokenize("1000+2000") == ["1000", "+", "2000"]


# ─── Evaluate tests ───

def test_evaluate_simple():
    assert evaluate("1+2") == 3


def test_evaluate_multi_digit():
    assert evaluate("12+3") == 15


def test_evaluate_subtract():
    assert evaluate("10-3") == 7


def test_evaluate_chain():
    assert evaluate("1+2+3") == 6


def test_evaluate_mixed():
    assert evaluate("100+50-30") == 120


def test_evaluate_negative_start():
    assert evaluate("-5+3") == -2


def test_evaluate_empty():
    assert evaluate("") == 0


# ─── Format tests ───

def test_format_simple():
    assert format_result("1+2") == "1+2 = 3"


def test_format_multi():
    assert format_result("12+3") == "12+3 = 15"


def test_format_error():
    """Invalid expression should return error message, not crash."""
    result = format_result("abc")
    assert "error" in result.lower() or "invalid" in result.lower()
