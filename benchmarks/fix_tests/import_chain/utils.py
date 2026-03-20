"""Utility functions — has bugs."""


def format_name(first: str, last: str) -> str:
    """Format a full name."""
    # BUG: doesn't handle None
    return f"{first.strip()} {last.strip()}"


def parse_config(raw: str) -> dict:
    """Parse key=value config string."""
    result = {}
    for line in raw.split("\n"):
        if "=" in line:
            key, value = line.split("=")  # BUG: only splits first =, but crashes if more than 2 parts
            result[key.strip()] = value.strip()
    return result
