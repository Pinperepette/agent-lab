"""Simple expression tokenizer — naive approach fails on edge cases."""


def tokenize(expr):
    """Tokenize a math expression into numbers and operators.

    BUG: splits on every character, doesn't handle multi-digit numbers.
    '12+3' → ['1', '2', '+', '3'] instead of ['12', '+', '3']
    """
    return list(expr.replace(" ", ""))


def evaluate(expr):
    """Evaluate a simple addition/subtraction expression.
    Only supports + and - with integers.

    Depends on tokenize() being correct.
    """
    tokens = tokenize(expr)
    if not tokens:
        return 0

    result = int(tokens[0])
    i = 1
    while i < len(tokens):
        op = tokens[i]
        # BUG: no bounds check, crashes if expression ends with operator
        num = int(tokens[i + 1])
        if op == "+":
            result += num
        elif op == "-":
            result -= num
        else:
            raise ValueError(f"Unknown operator: {op}")
        i += 2

    return result


def format_result(expr):
    """Format: 'expr = result'."""
    # BUG: doesn't handle evaluation errors gracefully
    result = evaluate(expr)
    return f"{expr} = {result}"
