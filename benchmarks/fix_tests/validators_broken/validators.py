"""Email and URL validators — has bugs."""
import re


def validate_email(email: str) -> bool:
    """Validate email address."""
    if not email or not isinstance(email, str):
        return False
    # BUG: pattern is wrong — doesn't require domain
    pattern = r'^[\w\.-]+@[\w\.-]+'
    return bool(re.match(pattern, email))


def validate_url(url: str) -> bool:
    """Validate URL."""
    if not url or not isinstance(url, str):
        return False
    # BUG: doesn't handle https, only http
    return url.startswith("http://")


def validate_phone(phone: str) -> bool:
    """Validate phone number (US format)."""
    if not phone or not isinstance(phone, str):
        return False
    cleaned = re.sub(r'[\s\-\(\)]', '', phone)
    # BUG: requires exactly 10 digits, doesn't handle +1 prefix
    return bool(re.match(r'^\d{10}$', cleaned))


def validate_ip(ip: str) -> bool:
    """Validate IPv4 address."""
    if not ip or not isinstance(ip, str):
        return False
    parts = ip.split('.')
    if len(parts) != 4:
        return False
    for part in parts:
        # BUG: doesn't check if part is numeric first
        num = int(part)
        if num < 0 or num > 255:
            return False
    return True
