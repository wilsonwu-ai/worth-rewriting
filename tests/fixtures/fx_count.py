"""Fixture module: `repeat(n)` calls the tiny function `tiny` n times."""


def tiny():
    return 1


def repeat(n):
    total = 0
    for _ in range(n):
        total += tiny()
    return total
