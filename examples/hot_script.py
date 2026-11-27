"""Example target: a script with one slow function and some cheap work.

Try:  python3 -m worth_rewriting forecast examples/hot_script.py
"""
import random


def count_duplicates(words):
    """Compares every pair on purpose, so it dominates the run."""
    total = 0
    for i in range(len(words)):
        for j in range(i + 1, len(words)):
            if words[i] == words[j]:
                total += 1
    return total


def tidy(words):
    return [w.strip().lower() for w in words]


def main():
    rng = random.Random(1)
    words = [f" W{rng.randrange(300)} " for _ in range(900)]
    return count_duplicates(tidy(words))


if __name__ == "__main__":
    print(main())
