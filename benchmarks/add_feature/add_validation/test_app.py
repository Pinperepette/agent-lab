"""Tests for validation — these define the expected behavior."""
import pytest
from app import register_user, update_email


class TestRegisterValid:
    def test_valid_user(self):
        user = register_user("Alice", "alice@example.com", 25)
        assert user["name"] == "Alice"
        assert user["email"] == "alice@example.com"
        assert user["age"] == 25

    def test_min_age(self):
        user = register_user("Bob", "bob@test.com", 13)
        assert user["age"] == 13


class TestRegisterNameValidation:
    def test_empty_name(self):
        with pytest.raises(ValueError, match="[Nn]ame"):
            register_user("", "a@b.com", 20)

    def test_too_short_name(self):
        with pytest.raises(ValueError, match="[Nn]ame"):
            register_user("A", "a@b.com", 20)

    def test_too_long_name(self):
        with pytest.raises(ValueError, match="[Nn]ame"):
            register_user("A" * 51, "a@b.com", 20)

    def test_special_chars_name(self):
        with pytest.raises(ValueError, match="[Nn]ame"):
            register_user("Alice<script>", "a@b.com", 20)


class TestRegisterEmailValidation:
    def test_invalid_email_no_at(self):
        with pytest.raises(ValueError, match="[Ee]mail"):
            register_user("Alice", "not-an-email", 20)

    def test_invalid_email_no_domain(self):
        with pytest.raises(ValueError, match="[Ee]mail"):
            register_user("Alice", "alice@", 20)

    def test_invalid_email_empty(self):
        with pytest.raises(ValueError, match="[Ee]mail"):
            register_user("Alice", "", 20)


class TestRegisterAgeValidation:
    def test_too_young(self):
        with pytest.raises(ValueError, match="[Aa]ge"):
            register_user("Alice", "a@b.com", 12)

    def test_too_old(self):
        with pytest.raises(ValueError, match="[Aa]ge"):
            register_user("Alice", "a@b.com", 121)

    def test_negative_age(self):
        with pytest.raises(ValueError, match="[Aa]ge"):
            register_user("Alice", "a@b.com", -1)


class TestUpdateEmail:
    def test_valid_update(self):
        user = register_user("Alice", "old@test.com", 25)
        updated = update_email(user, "new@test.com")
        assert updated["email"] == "new@test.com"

    def test_invalid_update(self):
        user = register_user("Alice", "old@test.com", 25)
        with pytest.raises(ValueError, match="[Ee]mail"):
            update_email(user, "not-valid")
