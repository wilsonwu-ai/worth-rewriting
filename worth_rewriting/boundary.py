"""Measure what one call across a language boundary costs on this machine.

The probe calls `labs` (absolute value of a C long) in libc through ctypes and
subtracts the cost of an equivalent plain Python call. What is left is the
price of leaving Python for foreign code and coming back: argument conversion,
the call itself and the result conversion. A rewrite that is called once per
item pays this on every call.

Each repeat times both loops back to back; the answer is the median of the
repeats. It is an estimate for one machine at one moment, and a real binding
(a Rust extension, say) can cost more or less than ctypes does.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import statistics
import time
from dataclasses import dataclass
from typing import Optional

from .render import fmt_ns


class BoundaryUnavailable(Exception):
    """Raised when no C library with `labs` can be loaded."""


@dataclass(frozen=True)
class BoundaryCost:
    """Result of one boundary measurement."""

    seconds: float          # extra cost of one foreign call over a plain Python call
    ctypes_seconds: float   # median time of one ctypes call to labs
    python_seconds: float   # median time of one plain Python call
    samples: tuple          # per-repeat differences, in seconds
    calls: int              # calls per timed loop
    library: str            # "libc" or "process"


def _load_labs():
    try:
        found = ctypes.util.find_library("c")
    except Exception:  # find_library can shell out and fail in odd environments
        found = None
    attempts = [found] if found else []
    attempts.append(None)
    last: Optional[BaseException] = None
    for name in attempts:
        try:
            lib = ctypes.CDLL(name)
            func = lib.labs
        except (OSError, AttributeError, TypeError) as exc:
            last = exc
            continue
        func.argtypes = [ctypes.c_long]
        func.restype = ctypes.c_long
        return func, ("libc" if name else "process")
    raise BoundaryUnavailable(f"no C library with labs could be loaded ({last})")


def _plain_labs(x: int) -> int:
    return -x if x < 0 else x


def _per_call(func, calls: int) -> float:
    start = time.perf_counter()
    for _ in range(calls):
        func(-5)
    return (time.perf_counter() - start) / calls


def measure_boundary(calls: int = 20000, repeats: int = 7) -> BoundaryCost:
    """Time the boundary crossing; raise BoundaryUnavailable without libc."""
    if calls < 1 or repeats < 1:
        raise ValueError("calls and repeats must be at least 1")
    labs, library = _load_labs()
    _per_call(labs, min(calls, 1000))      # warm up both paths
    _per_call(_plain_labs, min(calls, 1000))
    foreign, plain, diffs = [], [], []
    for _ in range(repeats):
        c = _per_call(labs, calls)
        p = _per_call(_plain_labs, calls)
        foreign.append(c)
        plain.append(p)
        diffs.append(c - p)
    median_diff = statistics.median(diffs)
    median_foreign = statistics.median(foreign)
    # If noise swallowed the difference, fall back to the whole foreign call time.
    seconds = median_diff if median_diff > 0 else median_foreign
    return BoundaryCost(seconds, median_foreign, statistics.median(plain), tuple(diffs), calls, library)


def resolve(override_ns: Optional[float] = None, calls: int = 20000, repeats: int = 7) -> tuple:
    """Return (seconds, note): a hand-set cost if given, else a measured one."""
    if override_ns is not None:
        if override_ns < 0:
            raise ValueError("boundary cost must not be negative")
        seconds = override_ns * 1e-9
        return seconds, f"Boundary cost per call set by hand: {fmt_ns(seconds)}."
    try:
        cost = measure_boundary(calls, repeats)
    except BoundaryUnavailable as exc:
        return 0.0, f"Boundary cost not measured ({exc}); forecasts leave it out."
    return cost.seconds, f"Boundary cost per call measured on this machine: {fmt_ns(cost.seconds)}."
