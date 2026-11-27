"""Fixture script: `run` calls `score` twelve times with distinctive arguments."""


def score(values, bonus):
    total = 0
    for _ in range(300):
        for v in values:
            total += v % 11
    return total + bonus


def run():
    for k in range(12):
        score([k + i for i in range(20)], 900000 + k * 1001)


if __name__ == "__main__":
    run()
