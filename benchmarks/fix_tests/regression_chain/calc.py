"""Calculator with division functions."""


def divide(a, b):
    """Divide a by b."""
    return a / b


def percentage(part, total):
    """Calculate what percentage 'part' is of 'total'."""
    return (part / total) * 100


def ratio(a, b):
    """Return the ratio a:b as a float."""
    return a / b


def safe_average(numbers):
    """Calculate the average of a list of numbers."""
    return sum(numbers) / len(numbers)
