"""Interleaved timing with an A/A control, and swapping a function into a running program.

One before-and-after pair of timings can look like a win that is only drift.
So each round times three arms, in an order that rotates from round to round:
the old code, the old code again, and the new code. The second old arm is the
A/A control: two runs of identical code show how far timings wander on their
own. Each arm's figure is the median over rounds. A gain inside the noise band
(the larger of a fixed floor and the A/A drift) is reported as unproven.
"""
from __future__ import annotations

import statistics
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable, Dict, Iterator, List

import sys

from .inputs import CheckError

ARMS = ("old", "old again", "new")
NOISE_FLOOR = 0.05   # single-run differences under about 5 percent are treated as noise


def rotation(round_index: int) -> tuple:
    """Order of the three arms in a round; it shifts by one each round."""
    k = round_index % len(ARMS)
    return ARMS[k:] + ARMS[:k]


@dataclass(frozen=True)
class Timing:
    """Medians per arm and the verdict on the gain."""

    old: float
    old_again: float
    new: float
    speedup: float       # median old time over median new time
    aa_drift: float      # |old again / old - 1|, the drift between two identical arms
    noise_band: float    # gains within this distance of 1.0 are unproven
    proven: bool
    rounds: int


def judge(speedup: float, aa_drift: float, floor: float = NOISE_FLOOR) -> tuple:
    """Return (noise_band, proven) for a measured speedup."""
    band = max(floor, aa_drift)
    return band, abs(speedup - 1.0) > band


def interleave(runners: Dict[str, Callable[[], float]], rounds: int) -> Dict[str, List[float]]:
    """Call each arm's runner once per round, rotating the order; collect seconds per arm."""
    if rounds < 1:
        raise ValueError("rounds must be at least 1")
    samples: Dict[str, List[float]] = {arm: [] for arm in ARMS}
    for r in range(rounds):
        for arm in rotation(r):
            samples[arm].append(runners[arm]())
    return samples


def summarise(samples: Dict[str, List[float]], floor: float = NOISE_FLOOR) -> Timing:
    """Medians, speedup, A/A drift and the proven flag from raw samples."""
    old = statistics.median(samples["old"])
    again = statistics.median(samples["old again"])
    new = statistics.median(samples["new"])
    speedup = old / new if new > 0 else float("inf")
    drift = abs(again / old - 1.0) if old > 0 else 0.0
    band, proven = judge(speedup, drift, floor)
    return Timing(old, again, new, speedup, drift, band, proven, len(samples["old"]))


@contextmanager
def swapped(old: Callable, new: Callable) -> Iterator[int]:
    """Replace `old` by `new` in every loaded module namespace that holds it.

    This covers `import mod; mod.f()` and `from mod import f` alike, because
    every namespace that points at the old function is rewritten, then
    restored on exit. Yields how many names were replaced.
    """
    changes = []
    for module in list(sys.modules.values()):
        try:
            namespace = module.__dict__
            items = list(namespace.items())
        except Exception:
            continue
        for name, value in items:
            if value is old:
                changes.append((namespace, name))
    if not changes:
        raise CheckError("the old function was not found as a top-level name in any loaded module")
    for namespace, name in changes:
        namespace[name] = new
    try:
        yield len(changes)
    finally:
        for namespace, name in changes:
            namespace[name] = old
