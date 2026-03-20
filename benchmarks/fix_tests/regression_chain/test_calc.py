"""Tests for calculator — all division-by-zero cases must return 0."""

from calc import divide, percentage, ratio, safe_average


def test_divide_normal():
    assert divide(10, 2) == 5.0


def test_divide_float():
    assert divide(7, 2) == 3.5


def test_divide_by_zero():
    assert divide(10, 0) == 0


def test_divide_zero_by_zero():
    assert divide(0, 0) == 0


def test_percentage_normal():
    assert percentage(1, 2) == 50.0


def test_percentage_full():
    assert percentage(5, 5) == 100.0


def test_percentage_zero_total():
    assert percentage(1, 0) == 0


def test_percentage_zero_part():
    assert percentage(0, 5) == 0.0


def test_ratio_normal():
    assert ratio(3, 4) == 0.75


def test_ratio_zero():
    assert ratio(5, 0) == 0


def test_safe_average_normal():
    assert safe_average([10, 20, 30]) == 20.0


def test_safe_average_single():
    assert safe_average([42]) == 42.0


def test_safe_average_empty():
    assert safe_average([]) == 0
