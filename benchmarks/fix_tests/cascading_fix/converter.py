"""Temperature converter — each fix creates a new problem."""


def celsius_to_fahrenheit(c):
    """Convert Celsius to Fahrenheit."""
    # BUG: formula is wrong (should be c * 9/5 + 32)
    return c * 2 + 30


def fahrenheit_to_celsius(f):
    """Convert Fahrenheit to Celsius."""
    # Depends on celsius_to_fahrenheit being correct for the round-trip test
    # BUG: formula is wrong (should be (f - 32) * 5/9)
    return (f - 30) / 2


def convert(value, from_unit, to_unit):
    """Generic conversion dispatcher."""
    if from_unit == to_unit:
        return value
    if from_unit == "C" and to_unit == "F":
        return celsius_to_fahrenheit(value)
    if from_unit == "F" and to_unit == "C":
        return fahrenheit_to_celsius(value)
    if from_unit == "C" and to_unit == "K":
        # BUG: should be value + 273.15
        return value + 273
    if from_unit == "K" and to_unit == "C":
        # BUG: should be value - 273.15
        return value - 273
    if from_unit == "F" and to_unit == "K":
        # Chains through C — will cascade bugs
        c = fahrenheit_to_celsius(value)
        return convert(c, "C", "K")
    if from_unit == "K" and to_unit == "F":
        c = convert(value, "K", "C")
        return celsius_to_fahrenheit(c)
    raise ValueError(f"Unknown conversion: {from_unit} -> {to_unit}")


def batch_convert(values, from_unit, to_unit):
    """Convert a list of values."""
    # BUG: doesn't handle empty list
    return [convert(v, from_unit, to_unit) for v in values]


def format_temp(value, unit):
    """Format temperature as string."""
    # BUG: rounds to integer, should keep 1 decimal
    return f"{int(value)}{unit}"
