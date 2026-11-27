"""Fixture script: reads a count from argv, calls `tick` that many times, prints, exits."""
import sys


def tick():
    return 1


def main():
    n = int(sys.argv[1])
    total = 0
    for _ in range(n):
        total += tick()
    print("total", total)
    return total


if __name__ == "__main__":
    main()
    sys.exit(0)
