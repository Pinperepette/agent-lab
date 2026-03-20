"""Simple calculator module — has bugs."""


def add(a, b):
    return a + b


def subtract(a, b):
    return a - b


def multiply(a, b):
    return a * b  # BUG: was a + b, should be a * b


def divide(a, b):
    return a / b  # BUG: no zero division check


def power(a, b):
    return a ** b


def factorial(n):
    if n == 0:
        return 1
    return n * factorial(n)  # BUG: should be factorial(n - 1)
