"""CSV-like data parser — multiple bugs at different depths."""


def parse_line(line):
    """Parse a single CSV line into fields."""
    # BUG 1 (easy): doesn't strip whitespace from fields
    return line.split(",")


def parse_data(text):
    """Parse multi-line CSV data into list of dicts.
    First line is headers, rest are rows.
    """
    lines = text.strip().split("\n")
    if not lines:
        return []

    headers = parse_line(lines[0])
    rows = []
    for line in lines[1:]:
        # BUG 2 (easy): doesn't skip empty lines
        fields = parse_line(line)
        row = {}
        for i, h in enumerate(headers):
            row[h] = fields[i]
        rows.append(row)
    return rows


def get_field(row, field, default=None):
    """Get a field from a row, with type conversion."""
    val = row.get(field, default)
    if val is None:
        return default
    # BUG 3 (medium): doesn't handle quoted strings with commas
    # BUG 4 (medium): doesn't strip the field name when looking up
    return val


def summarize(data, field):
    """Summarize a numeric field: sum, avg, count."""
    values = []
    for row in data:
        val = get_field(row, field)
        if val is not None:
            # BUG 5 (edge): doesn't convert string to number
            values.append(val)

    if not values:
        return {"sum": 0, "avg": 0, "count": 0}

    # BUG 6 (edge): doesn't handle mixed types (some rows missing the field)
    total = sum(values)
    return {
        "sum": total,
        "avg": total / len(values),
        "count": len(values),
    }
