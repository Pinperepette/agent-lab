"""Tests for validators — several will fail."""
import pytest
from validators import validate_email, validate_url, validate_phone, validate_ip


class TestEmail:
    def test_valid_email(self):
        assert validate_email("user@example.com") is True

    def test_valid_email_subdomain(self):
        assert validate_email("user@mail.example.com") is True

    def test_invalid_no_domain_ext(self):
        # "user@example" should be invalid (no TLD)
        assert validate_email("user@example") is False

    def test_invalid_empty(self):
        assert validate_email("") is False

    def test_invalid_no_at(self):
        assert validate_email("userexample.com") is False


class TestUrl:
    def test_http(self):
        assert validate_url("http://example.com") is True

    def test_https(self):
        assert validate_url("https://example.com") is True

    def test_invalid_no_scheme(self):
        assert validate_url("example.com") is False

    def test_invalid_ftp(self):
        assert validate_url("ftp://example.com") is False

    def test_empty(self):
        assert validate_url("") is False


class TestPhone:
    def test_10_digits(self):
        assert validate_phone("5551234567") is True

    def test_formatted(self):
        assert validate_phone("(555) 123-4567") is True

    def test_with_country_code(self):
        assert validate_phone("+1 555 123 4567") is True

    def test_too_short(self):
        assert validate_phone("12345") is False

    def test_empty(self):
        assert validate_phone("") is False


class TestIp:
    def test_valid(self):
        assert validate_ip("192.168.1.1") is True

    def test_valid_zeros(self):
        assert validate_ip("0.0.0.0") is True

    def test_valid_max(self):
        assert validate_ip("255.255.255.255") is True

    def test_invalid_too_high(self):
        assert validate_ip("256.1.1.1") is False

    def test_invalid_letters(self):
        assert validate_ip("abc.def.ghi.jkl") is False

    def test_invalid_too_few_parts(self):
        assert validate_ip("192.168.1") is False

    def test_empty(self):
        assert validate_ip("") is False
