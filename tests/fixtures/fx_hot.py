"""Fixture program with one planted hot spot: `hot` does almost all the work."""


def cold(n):
    return sum(range(n))


def hot(n):
    total = 0
    for i in range(n):
        for j in range(200):
            total += (i * j) % 7
    return total


def main():
    cold(1000)
    return hot(1500)


if __name__ == "__main__":
    main()
