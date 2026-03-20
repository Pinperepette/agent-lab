"""Tests define the validation contract."""

import pytest
from app import create_user


def test_valid_user():
    user = create_user("test@email.com", 30)
    assert user["email"] == "test@email.com"
    assert user["age"] == 30


def test_valid_edge_age():
    user = create_user("a@b.com", 1)
    assert user["age"] == 1


def test_invalid_email_no_at():
    with pytest.raises(ValueError):
        create_user("invalid", 30)


def test_invalid_email_no_domain():
    with pytest.raises(ValueError):
        create_user("user@", 30)


def test_invalid_email_no_tld():
    with pytest.raises(ValueError):
        create_user("user@domain", 30)


def test_invalid_email_empty():
    with pytest.raises(ValueError):
        create_user("", 30)


def test_invalid_age_negative():
    with pytest.raises(ValueError):
        create_user("test@email.com", -1)


def test_invalid_age_zero():
    with pytest.raises(ValueError):
        create_user("test@email.com", 0)


def test_invalid_age_too_old():
    with pytest.raises(ValueError):
        create_user("test@email.com", 200)


def test_invalid_both():
    with pytest.raises(ValueError):
        create_user("", -5)
