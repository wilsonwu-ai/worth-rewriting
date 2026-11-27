"""Fixture program that is mostly waiting: twenty short sleeps and almost no compute."""
import time


def wait_for_reply():
    time.sleep(0.003)


def main():
    for _ in range(20):
        wait_for_reply()
    return sum(range(100))


if __name__ == "__main__":
    main()
