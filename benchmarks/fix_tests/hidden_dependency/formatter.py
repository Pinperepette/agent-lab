"""Name formatting utilities."""


def normalize_name(name):
    """Normalize a name: strip whitespace and title-case."""
    return name.strip().title()
