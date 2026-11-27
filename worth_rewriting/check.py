"""Check a rewrite: outputs must match first, then the gain is timed and set beside the forecast.

Order matters. The old and new implementations run on every recorded input
and on generated edge cases. If any output differs (return value, exception
type, or the arguments as the call left them) no gain is reported at all.

Only after that does timing start. Per-call timing runs over the recorded
inputs; whole-program timing runs the program once per arm, swapping the new
function in for the old one. Both use interleaved rounds with an A/A control
(see timing.py). The forecast shown next to the measured whole-program gain
is Amdahl's law with the old function's total share of the program (it
stands in for the whole call, callees included) and the measured per-call
speedup. The new function is timed as called, so any boundary cost is already
inside its time and is not subtracted a second time.

Not covered: functions with keyword-only parameters get only positional
inputs, and per-call timing uses the recorded inputs, which may not look like
every call the program makes.
"""
from __future__ import annotations

import contextlib
import copy
import gc
import io
import math
import os
import random
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence

from .forecast import amdahl_gain
from .inputs import CheckError, edge_variants
from .profiler import load_callable, prepare, run_profile
from .render import fmt_pct, fmt_seconds, fmt_x
from .timing import NOISE_FLOOR, Timing, interleave, summarise, swapped

TARGET_SECONDS = 0.01   # each timed arm should run at least this long, so repeat tiny inputs
MAX_REPS = 500


def same_value(a: object, b: object, tol: float = 0.0) -> bool:
    """Strict equality: same type, same value, same sign of zero; NaN equals NaN.

    With tol > 0 floats may differ by that relative and absolute amount.
    """
    if type(a) is not type(b):
        return False
    if isinstance(a, float):
        if math.isnan(a) or math.isnan(b):
            return math.isnan(a) and math.isnan(b)
        if tol > 0:
            return math.isclose(a, b, rel_tol=tol, abs_tol=tol)
        return a == b and math.copysign(1.0, a) == math.copysign(1.0, b)
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(same_value(x, y, tol) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same_value(a[k], b[k], tol) for k in a)
    return a == b


def outcome(fn: Callable, args: Sequence) -> tuple:
    """Call fn on a private copy of args; return (kind, value-or-exception-name, args-after)."""
    work = copy.deepcopy(list(args))
    try:
        value = fn(*work)
    except Exception as exc:  # the type name is what we compare
        return ("raise", type(exc).__name__, work)
    return ("value", value, work)


def _same_outcome(a: tuple, b: tuple, tol: float) -> bool:
    return a[0] == b[0] and same_value(a[1], b[1], tol) and same_value(a[2], b[2], tol)


def _short(obj: object, limit: int = 90) -> str:
    text = repr(obj)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _describe(result: tuple) -> str:
    if result[0] == "raise":
        return f"raises {result[1]}"
    return f"returns {_short(result[1])}, arguments left as {_short(result[2])}"


@dataclass(frozen=True)
class Mismatch:
    """One input on which the old and new outputs differ."""

    index: int
    origin: str       # "recorded" or "edge"
    args: str
    old: str
    new: str


@dataclass
class CheckReport:
    """Everything `run_check` found."""

    n_recorded: int
    n_edge: int
    mismatches: List[Mismatch]
    kernel: Optional[Timing] = None
    program: Optional[Timing] = None
    share: Optional[float] = None
    forecast_gain: Optional[float] = None
    notes: List[str] = field(default_factory=list)

    @property
    def equivalent(self) -> bool:
        """True when no input produced different outputs."""
        return not self.mismatches


def compare_inputs(old_fn: Callable, new_fn: Callable, labelled: Sequence[tuple],
                   tol: float = 0.0) -> List[Mismatch]:
    """Run both functions on each (origin, args) pair and list every difference."""
    found = []
    for i, (origin, args) in enumerate(labelled):
        a = outcome(old_fn, args)
        b = outcome(new_fn, args)
        if not _same_outcome(a, b, tol):
            found.append(Mismatch(i, origin, _short(list(args)), _describe(a), _describe(b)))
    return found


def _run_batches(fn: Callable, batches: list) -> float:
    gc.collect()
    gc.disable()
    try:
        start = time.perf_counter()
        for batch in batches:
            for args in batch:
                try:
                    fn(*args)
                except Exception:
                    pass
        return time.perf_counter() - start
    finally:
        gc.enable()


def time_kernel(old_fn: Callable, new_fn: Callable, inputs: Sequence[Sequence],
                rounds: int, floor: float = NOISE_FLOOR) -> Timing:
    """Time one pass over the inputs per arm (repeated enough to be measurable)."""
    base = [list(a) for a in inputs]
    first = _run_batches(old_fn, [copy.deepcopy(base)])
    reps = max(1, min(MAX_REPS, math.ceil(TARGET_SECONDS / max(first, 1e-7))))

    def arm(fn: Callable) -> Callable[[], float]:
        def go() -> float:
            batches = [copy.deepcopy(base) for _ in range(reps)]
            return _run_batches(fn, batches) / reps
        return go

    return summarise(interleave({"old": arm(old_fn), "old again": arm(old_fn), "new": arm(new_fn)},
                                rounds), floor)


def time_program(program: str, program_args: Sequence[str], paths: Sequence[str], old_fn: Callable,
                 new_fn: Callable, rounds: int, floor: float = NOISE_FLOOR) -> Timing:
    """Time the whole program with the old function, again, and with the new one swapped in."""
    run = prepare(program, program_args, paths)

    def once() -> float:
        gc.collect()
        with contextlib.redirect_stdout(io.StringIO()):
            start = time.perf_counter()
            run()
            return time.perf_counter() - start

    def patched() -> float:
        with swapped(old_fn, new_fn):
            return once()

    once()  # warm-up: imports and first-run costs stay out of the arms
    return summarise(interleave({"old": once, "old again": once, "new": patched}, rounds), floor)


def _find_old_stat(profile, old_fn: Callable):
    code = getattr(old_fn, "__code__", None)
    if code is None:
        return None
    here = os.path.realpath(code.co_filename)
    for stat in profile.stats:
        if (stat.name == code.co_name and stat.lineno == code.co_firstlineno
                and os.path.realpath(stat.filename) == here):
            return stat
    return None


def run_check(old_spec: str, new_spec: str, inputs: Sequence[Sequence], *,
              program: Optional[str] = None, program_args: Sequence[str] = (),
              paths: Sequence[str] = (), tol: float = 0.0, rounds: int = 7, program_rounds: int = 5,
              share: Optional[float] = None, edge_cases: bool = True, edge_max_len: int = 2000,
              max_edge: int = 200, seed: int = 0, noise_floor: float = NOISE_FLOOR,
              big_ints: bool = False) -> CheckReport:
    """Compare old and new on the inputs, then time them and set the gain beside the forecast."""
    old_fn = load_callable(old_spec, paths)
    new_fn = load_callable(new_spec, paths)
    recorded = [list(a) for a in inputs]
    if not recorded:
        raise CheckError("no inputs: give at least one recorded argument list")
    edge = (edge_variants(recorded, random.Random(seed), max_edge, edge_max_len, big_ints)
            if edge_cases else [])
    labelled = [("recorded", a) for a in recorded] + [("edge", a) for a in edge]
    report = CheckReport(len(recorded), len(edge), compare_inputs(old_fn, new_fn, labelled, tol))
    if report.mismatches:
        report.notes.append("No gain is reported because the outputs differ.")
        return report
    report.kernel = time_kernel(old_fn, new_fn, recorded, rounds, noise_floor)
    if program is None:
        return report
    report.program = time_program(program, program_args, paths, old_fn, new_fn, program_rounds, noise_floor)
    if share is None:
        stat = _find_old_stat(run_profile(program, program_args, paths), old_fn)
        if stat is None:
            report.notes.append("The old function was not found in the program's profile, so no forecast is shown.")
        else:
            share = stat.total_share
    if share is not None:
        report.share = share
        report.forecast_gain = amdahl_gain(min(1.0, max(0.0, share)), report.kernel.speedup)
    return report


def _timing_lines(label: str, t: Timing, unit: str) -> List[str]:
    verdict = "proven" if t.proven else "unproven, inside the noise band"
    return [
        f"{label} (median of {t.rounds} interleaved rounds, {unit}):",
        f"  old {fmt_seconds(t.old)}, old again {fmt_seconds(t.old_again)} (A/A control), new {fmt_seconds(t.new)}",
        f"  measured gain {fmt_x(t.speedup)}; A/A drift {fmt_pct(t.aa_drift)}; "
        f"noise band {fmt_pct(t.noise_band)}; the gain is {verdict}",
    ]


def format_report(report: CheckReport) -> str:
    """Human-readable result: equivalence first, then timing, then forecast beside measurement."""
    if report.equivalent:
        lines = [f"Equivalence: EQUIVALENT on {report.n_recorded} recorded inputs "
                 f"and {report.n_edge} generated edge cases."]
    else:
        total = report.n_recorded + report.n_edge
        lines = [f"Equivalence: NOT EQUIVALENT, {len(report.mismatches)} of {total} inputs differ."]
        for m in report.mismatches[:5]:
            lines += [f"  {m.origin} input {_short(m.args)}", f"    old {m.old}", f"    new {m.new}"]
    if report.kernel is not None:
        lines += _timing_lines("Per-call timing", report.kernel, "one pass over the recorded inputs")
    if report.program is not None:
        lines += _timing_lines("Whole program", report.program, "one run")
    if report.forecast_gain is not None and report.program is not None:
        lines.append(f"Forecast from share {fmt_pct(report.share)} and measured kernel speedup "
                     f"{fmt_x(report.kernel.speedup)}: {fmt_x(report.forecast_gain)}")
        lines.append(f"Measured whole-program gain: {fmt_x(report.program.speedup)}")
    lines += report.notes
    return "\n".join(lines)
