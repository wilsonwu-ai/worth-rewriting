"""Four seeded workloads with known shapes, used by the bench and its test.

Each takes (seed, size) and returns a number, so repeated runs can be compared.
Sizes come in a full and a quick setting (see SIZES).

* hot_spot: one quadratic function holds nearly all the time.
* flat: ten stages, each doing the same amount of work.
* waiting: short sleeps with a little compute between them.
* chatty: a tiny function called hundreds of thousands of times.

`count_pairs` also has a plain Python fix, `count_pairs_fast`, used by the bench
to compare a forecast with a measured gain.
"""
from __future__ import annotations

import random
import time


def count_pairs(items, target):
    """Count index pairs i < j with items[i] + items[j] == target (quadratic)."""
    total = 0
    n = len(items)
    for i in range(n):
        a = items[i]
        for j in range(i + 1, n):
            if a + items[j] == target:
                total += 1
    return total


def count_pairs_fast(items, target):
    """Same answer as count_pairs in one pass, using a table of what was seen."""
    seen = {}
    total = 0
    for x in items:
        total += seen.get(target - x, 0)
        seen[x] = seen.get(x, 0) + 1
    return total


def checksum(items):
    """A small linear pass, so the hot spot is not the whole program."""
    acc = 0
    for k, x in enumerate(items):
        acc = (acc * 31 + x + k) % 1000003
    return acc


def hot_spot(seed, size):
    """One hot function plus a little linear work."""
    items = list(random.Random(seed).randbytes(size))
    return count_pairs(items, 255) + checksum(items)


def stage_0(n):
    t = 0
    for i in range(n):
        t += (i * 3 + 0) % 7
    return t


def stage_1(n):
    t = 0
    for i in range(n):
        t += (i * 3 + 1) % 7
    return t


def stage_2(n):
    t = 0
    for i in range(n):
        t += (i * 3 + 2) % 7
    return t


def stage_3(n):
    t = 0
    for i in range(n):
        t += (i * 3 + 3) % 7
    return t


def stage_4(n):
    t = 0
    for i in range(n):
        t += (i * 3 + 4) % 7
    return t


def stage_5(n):
    t = 0
    for i in range(n):
        t += (i * 3 + 5) % 7
    return t


def stage_6(n):
    t = 0
    for i in range(n):
        t += (i * 3 + 6) % 7
    return t


def stage_7(n):
    t = 0
    for i in range(n):
        t += (i * 3 + 7) % 7
    return t


def stage_8(n):
    t = 0
    for i in range(n):
        t += (i * 3 + 8) % 7
    return t


def stage_9(n):
    t = 0
    for i in range(n):
        t += (i * 3 + 9) % 7
    return t


def flat(seed, size):
    """Ten near-identical stages; no single function dominates."""
    stages = (stage_0, stage_1, stage_2, stage_3, stage_4, stage_5, stage_6, stage_7, stage_8, stage_9)
    offset = random.Random(seed).randrange(3)
    return sum(stage(size + offset) for stage in stages)


def wait_for_reply():
    """Stands in for a short network or disk wait."""
    time.sleep(0.002)


def mix(x):
    return int(x * 1000) % 97


def waiting(seed, size):
    """`size` short waits, each followed by a little compute."""
    rng = random.Random(seed)
    total = 0
    for _ in range(size):
        wait_for_reply()
        total += mix(rng.random())
    return total


def step(x):
    return (x * 31 + 7) & 1023


def chatty(seed, size):
    """One tiny function called once per item."""
    data = random.Random(seed).randbytes(size)
    acc = 0
    for b in data:
        acc += step(b)
    return acc


# (label, function name, designated hot function or None for "the top one"), then sizes (full, quick)
WORKLOADS = (
    ("hot spot", "hot_spot", "count_pairs"),
    ("flat", "flat", None),
    ("waiting", "waiting", None),
    ("chatty", "chatty", "step"),
)

SIZES = {
    "hot_spot": (1500, 400),
    "flat": (60000, 6000),
    "waiting": (40, 10),
    "chatty": (200000, 20000),
}
