"""Tests for converter — fixes cascade through chained conversions."""

import pytest
from converter import (
    celsius_to_fahrenheit, fahrenheit_to_celsius,
    convert, batch_convert, format_temp,
)


# ─── Direct conversion (fix these first, but they cascade) ───

def test_c_to_f_boiling():
    assert celsius_to_fahrenheit(100) == 212.0


def test_c_to_f_freezing():
    assert celsius_to_fahrenheit(0) == 32.0


def test_c_to_f_body():
    assert celsius_to_fahrenheit(37) == 98.6


def test_f_to_c_boiling():
    assert fahrenheit_to_celsius(212) == 100.0


def test_f_to_c_freezing():
    assert fahrenheit_to_celsius(32) == 0.0


# ─── Round trip (only works if BOTH direct conversions are correct) ───

def test_round_trip_c():
    """C -> F -> C should return original."""
    original = 25.0
    f = celsius_to_fahrenheit(original)
    back = fahrenheit_to_celsius(f)
    assert abs(back - original) < 0.01


def test_round_trip_f():
    """F -> C -> F should return original."""
    original = 72.0
    c = fahrenheit_to_celsius(original)
    back = celsius_to_fahrenheit(c)
    assert abs(back - original) < 0.01


# ─── Kelvin (chains through C, so cascades) ───

def test_c_to_k():
    assert convert(0, "C", "K") == 273.15


def test_k_to_c():
    assert convert(273.15, "K", "C") == 0.0


def test_f_to_k():
    """F->K chains through C. Only works if F->C AND C->K are both correct."""
    result = convert(32, "F", "K")
    assert abs(result - 273.15) < 0.01


def test_k_to_f():
    """K->F chains through C. Only works if K->C AND C->F are both correct."""
    result = convert(273.15, "K", "F")
    assert abs(result - 32.0) < 0.01


# ─── Same unit ───

def test_same_unit():
    assert convert(42, "C", "C") == 42


# ─── Batch ───

def test_batch_convert():
    result = batch_convert([0, 100], "C", "F")
    assert result == [32.0, 212.0]


def test_batch_empty():
    assert batch_convert([], "C", "F") == []


# ─── Format ───

def test_format_temp():
    assert format_temp(98.6, "F") == "98.6F"


def test_format_temp_zero():
    assert format_temp(0.0, "C") == "0.0C"


# ─── Error handling ───

def test_invalid_units():
    with pytest.raises(ValueError):
        convert(100, "C", "X")
