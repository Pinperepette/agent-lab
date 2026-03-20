"""User service layer."""

from formatter import normalize_name


def get_display_name(user):
    """Get a display-friendly name for a user."""
    return normalize_name(user["name"])
