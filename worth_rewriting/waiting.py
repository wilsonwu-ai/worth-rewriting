"""Tell time spent waiting apart from time spent computing.

A faster language cannot shorten a wait. Two signals are used, and both are
imperfect:

1. Known blocking calls. Time inside `time.sleep`, `select`, socket methods,
   blocking reads, lock acquires and similar is counted as waiting. The list
   in `WAIT_MARKERS` is all the profile can see; a blocking call that is not
   on it is not recognised.
2. Wall clock versus CPU clock. If the process burned far less CPU time than
   the wall time that passed, something was waiting, even something we could
   not name. This gap is reported but it does not label a single function.

The waiting verdict therefore rests on an assumption: waiting is measured from
known blocking calls only, plus the process-wide CPU gap.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict

WAIT_MARKERS = (
    "time.sleep",
    "select.select",
    "select.poll",
    "select.epoll",
    "select.kqueue",
    "_socket.socket",
    "_ssl._SSLSocket",
    "posix.read",
    "posix.wait",
    "builtins.input",
    "_thread.lock",
    "_thread.RLock",
)

WAIT_SHARE = 0.5      # a function (or the profile) is "mostly waiting" at or above this share
CPU_TO_WALL = 0.5     # CPU time under this fraction of wall time also marks a profile as waiting

ASSUMPTION = (
    "Waiting is measured from known blocking calls only (sleep, select, socket, "
    "lock and blocking read calls) plus the gap between wall time and CPU time."
)


def is_wait_call(filename: str, funcname: str) -> bool:
    """True when a built-in function name is on the list of known blocking calls."""
    if filename != "~":
        return False
    return any(marker in funcname for marker in WAIT_MARKERS)


def is_wait_stat(stat) -> bool:
    """True when this profile entry is itself a known blocking call."""
    return is_wait_call(stat.filename, stat.name)


def wait_fractions(profile) -> Dict[str, float]:
    """Estimate, per function, the fraction of its total time spent in blocking calls.

    A blocking call counts as 1.0. A caller's figure sums what its callees spent
    waiting on its behalf, passed upward through the call graph. It is
    approximate: the profiler records time per caller and callee pair, not per
    full call path.
    """
    callees: dict = {}
    for stat in profile.stats:
        for edge in stat.callers:
            callees.setdefault(edge.key, []).append((stat, edge))
    memo: dict = {}

    def fraction(stat, stack: frozenset) -> float:
        if is_wait_stat(stat):
            return 1.0
        if stat.key in memo:
            return memo[stat.key]
        if stat.key in stack or stat.total_time <= 0:
            return 0.0
        inner = stack | {stat.key}
        waited = 0.0
        for callee, edge in callees.get(stat.key, ()):
            if is_wait_stat(callee):
                waited += edge.seconds
            else:
                waited += fraction(callee, inner) * edge.total_seconds
        value = min(1.0, waited / stat.total_time)
        memo[stat.key] = value
        return value

    return {stat.key: fraction(stat, frozenset()) for stat in profile.stats}


@dataclass(frozen=True)
class WaitingReport:
    """Profile-level view of waiting."""

    wall_seconds: float
    cpu_seconds: float
    cpu_to_wall: float
    wait_seconds: float
    wait_share: float
    mostly_waiting: bool
    reasons: tuple
    assumption: str = ASSUMPTION


def analyse(profile, share_threshold: float = WAIT_SHARE,
            cpu_threshold: float = CPU_TO_WALL) -> WaitingReport:
    """Compare time in known blocking calls, and CPU time, with the whole run."""
    wait = sum(s.own_time for s in profile.stats if is_wait_stat(s))
    share = wait / profile.total_seconds if profile.total_seconds > 0 else 0.0
    ratio = profile.cpu_seconds / profile.wall_seconds if profile.wall_seconds > 0 else 1.0
    reasons = []
    if share >= share_threshold:
        reasons.append("most profiled time is inside known blocking calls")
    if ratio < cpu_threshold:
        reasons.append("CPU time is far below wall time")
    return WaitingReport(
        wall_seconds=profile.wall_seconds, cpu_seconds=profile.cpu_seconds, cpu_to_wall=ratio,
        wait_seconds=wait, wait_share=share, mostly_waiting=bool(reasons), reasons=tuple(reasons),
    )
