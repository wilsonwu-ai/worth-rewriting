"""A small program that calls pairs_slow.count_pairs eight times on seeded data.

Try:  python3 -m worth_rewriting brief examples/pairs_program.py
"""
import random

from pairs_slow import count_pairs


def main():
    total = 0
    for seed in range(8):
        items = list(random.Random(seed).randbytes(700))
        total += count_pairs(items, 255)
    return total


if __name__ == "__main__":
    print(main())
