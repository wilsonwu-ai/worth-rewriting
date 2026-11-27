"""Amdahl's law applied to a rewrite, with the cost of crossing into the new language.

Terms. `p` is the share of whole-program time that the rewritten code covers.
`s` is how many times faster the rewritten code runs (the kernel speedup).

* Ceiling: 1 / (1 - p). The most the whole program can speed up even if the
  rewritten code took no time at all.
* Gain at s: 1 / ((1 - p) + p / s).
* Gain with boundary cost: 1 / ((1 - p) + p / s + crossings * c / T), where c
  is the measured cost of one foreign call and T is the profiled total time.
  This is the same law with the crossings added back as extra time.

Which share is used. `basis="own"` (the default) uses a function's own time:
the forecast covers rewriting that function's body while everything it calls
stays where it is. `basis="total"` uses time including callees: the forecast
covers rewriting the function together with everything below it, which is the
right basis for a loop that calls many helpers. In both cases the number of
boundary crossings is the function's primitive call count (calls not made by
itself), because a recursive rewrite stays on its own side of the boundary.

The verdict is a forecast, not a gate: it never blocks anything. Times come
from cProfile, which adds a cost to every call, so a function built from many
tiny calls looks heavier than it is and the forecast leans optimistic there.
"""
from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass
from typing import Optional, Sequence

from . import waiting
from .render import fmt_pct, fmt_seconds, fmt_x

DEFAULT_SPEEDUP = 10.0
DEFAULT_THRESHOLD = 1.2
BASES = ("own", "total")

WORTH_IT = "worth it"
NOT_WORTH_IT = "not worth it"
WAITING_ON_IO = "waiting on I/O"


def _check_share(p: float) -> None:
    if not 0.0 <= p <= 1.0:
        raise ValueError(f"share must be between 0 and 1, got {p}")


def amdahl_ceiling(p: float) -> float:
    """Most the whole program can speed up if the covered share took zero time."""
    _check_share(p)
    if p >= 1.0:
        return math.inf
    return 1.0 / (1.0 - p)


def amdahl_gain(p: float, s: float) -> float:
    """Whole-program speedup when share p runs s times faster."""
    _check_share(p)
    if s <= 0:
        raise ValueError("kernel speedup must be positive")
    return 1.0 / ((1.0 - p) + p / s)


def adjusted_gain(p: float, s: float, crossings: float, boundary_seconds: float,
                  total_seconds: float) -> float:
    """Amdahl gain with `crossings * boundary_seconds` added back as extra time."""
    _check_share(p)
    if s <= 0:
        raise ValueError("kernel speedup must be positive")
    extra = (crossings * boundary_seconds / total_seconds) if total_seconds > 0 else 0.0
    return 1.0 / ((1.0 - p) + p / s + extra)


def required_speedup(p: float, target: float, crossings: float = 0.0,
                     boundary_seconds: float = 0.0, total_seconds: float = 0.0) -> Optional[float]:
    """Kernel speedup at which the forecast just reaches `target`, or None if none does.

    Solves 1 / ((1 - p) + p / s + b) = target for s, where b is the boundary
    term. Returns None when even an infinitely fast kernel stays below target.
    """
    _check_share(p)
    if target <= 0:
        raise ValueError("target must be positive")
    extra = (crossings * boundary_seconds / total_seconds) if total_seconds > 0 else 0.0
    room = 1.0 / target - (1.0 - p) - extra
    if room <= 0 or p <= 0:
        return None
    return p / room


@dataclass(frozen=True)
class Forecast:
    """The forecast and verdict for one function."""

    key: str
    name: str
    location: str
    basis: str
    share: float
    seconds: float
    calls: int                 # boundary crossings assumed
    ceiling: float
    speedup: float
    gain_no_boundary: float
    boundary_seconds: float    # total cost of all crossings over the run
    gain: float                # forecast with the boundary cost
    verdict: str
    reason: str
    next_candidate: Optional[str] = None
    next_gain: Optional[float] = None
    next_verdict: Optional[str] = None


def forecast_function(profile, stat, speedup: float = DEFAULT_SPEEDUP, boundary_seconds: float = 0.0,
                      threshold: float = DEFAULT_THRESHOLD, basis: str = "own",
                      wait_fracs: Optional[dict] = None, suggest: bool = True) -> Forecast:
    """Forecast one function. `boundary_seconds` is the cost of one foreign call."""
    if basis not in BASES:
        raise ValueError(f"basis must be one of {BASES}")
    if speedup <= 0:
        raise ValueError("kernel speedup must be positive")
    if wait_fracs is None:
        wait_fracs = waiting.wait_fractions(profile)
    p = min(1.0, max(0.0, stat.own_share if basis == "own" else stat.total_share))
    seconds = stat.own_time if basis == "own" else stat.total_time
    crossings = stat.primitive_calls
    ceiling = amdahl_ceiling(p)
    plain = amdahl_gain(p, speedup)
    total = profile.total_seconds
    gain = adjusted_gain(p, speedup, crossings, boundary_seconds, total)
    spent = crossings * boundary_seconds
    wait = wait_fracs.get(stat.key, 0.0)
    boundary_hit = False
    if wait >= waiting.WAIT_SHARE:
        verdict = WAITING_ON_IO
        reason = (f"{fmt_pct(wait)} of this function's time is spent in blocking calls, "
                  "which a faster language does not shorten")
    elif not stat.rewritable:
        verdict = NOT_WORTH_IT
        reason = "built-in or library code; look at its callers in your own code"
    elif gain >= threshold:
        verdict = WORTH_IT
        reason = f"the forecast {fmt_x(gain)} reaches the {fmt_x(threshold)} threshold"
    elif plain >= threshold:
        verdict = NOT_WORTH_IT
        boundary_hit = True
        reason = (f"without boundary cost the forecast is {fmt_x(plain)}, but {crossings} crossings "
                  f"add {fmt_seconds(spent)} and pull it down to {fmt_x(gain)}")
    elif ceiling < threshold:
        verdict = NOT_WORTH_IT
        reason = f"the ceiling {fmt_x(ceiling)} is below the {fmt_x(threshold)} threshold"
    else:
        verdict = NOT_WORTH_IT
        reason = (f"at {speedup:g}x the forecast is {fmt_x(gain)}, "
                  f"below the {fmt_x(threshold)} threshold")
    result = Forecast(
        key=stat.key, name=stat.name, location=stat.location, basis=basis, share=p, seconds=seconds,
        calls=crossings, ceiling=ceiling, speedup=speedup, gain_no_boundary=plain,
        boundary_seconds=spent, gain=gain, verdict=verdict, reason=reason,
    )
    if suggest and boundary_hit:
        best = _best_caller(profile, stat, speedup, boundary_seconds, threshold, wait_fracs)
        if best is not None and best.gain > gain:
            result = dataclasses.replace(
                result, next_candidate=best.name, next_gain=best.gain, next_verdict=best.verdict)
    return result


def _best_caller(profile, stat, speedup, boundary_seconds, threshold, wait_fracs) -> Optional[Forecast]:
    """Forecast each rewritable caller as a whole subtree and return the best one."""
    best = None
    for edge in stat.callers:
        caller = profile.by_key.get(edge.key)
        if caller is None or not caller.rewritable:
            continue
        cand = forecast_function(profile, caller, speedup, boundary_seconds, threshold,
                                 "total", wait_fracs, suggest=False)
        if cand.verdict == WAITING_ON_IO:
            continue
        if best is None or cand.gain > best.gain:
            best = cand
    return best


def forecast_profile(profile, speedup: float = DEFAULT_SPEEDUP, boundary_seconds: float = 0.0,
                     threshold: float = DEFAULT_THRESHOLD, basis: str = "own",
                     top: Optional[int] = None, include_all: bool = False) -> Sequence[Forecast]:
    """Forecast every function worth listing, largest share first.

    By default only your own code and blocking calls are listed; `include_all`
    adds built-in and library functions too.
    """
    fracs = waiting.wait_fractions(profile)
    rows = []
    for stat in profile.stats:
        if not include_all and not (stat.rewritable or fracs.get(stat.key, 0.0) >= waiting.WAIT_SHARE):
            continue
        rows.append(forecast_function(profile, stat, speedup, boundary_seconds, threshold, basis, fracs))
    rows.sort(key=lambda f: (-f.share, f.key))
    return rows if top is None else rows[:top]
