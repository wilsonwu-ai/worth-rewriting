"""Write REWRITE_BRIEF.md: a numbered procedure a coding agent can follow.

The brief names the function worth rewriting, its share of runtime, its calls
and callers (from the profile), the shapes of the arguments seen on the first
calls (from a sampling hook), the forecast, an equivalence check to pass and a
timing gate to meet.

Held-out inputs. Every few sampled calls are written to a second file that
the brief does not describe or quote, so a rewrite cannot be fitted to every
example the author saw. `check` replays that file. The brief asks the author
not to open it; nothing enforces that, it is a request.

Argument recording only keeps plain JSON values (None, bool, int, float, str,
lists and string-keyed dicts of those). Other arguments are described by type
and size but cannot be replayed.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
from dataclasses import dataclass
from typing import List, Optional, Sequence

from .forecast import (DEFAULT_SPEEDUP, DEFAULT_THRESHOLD, Forecast, forecast_function,
                       required_speedup)
from .profiler import FuncStat, Profile, prepare, run_profile
from .render import fmt_ns, fmt_pct, fmt_seconds, fmt_x, markdown_table
from .timing import NOISE_FLOOR

MAX_JSON_CHARS = 100_000
_CO_VARARGS = 0x04


@dataclass(frozen=True)
class ArgShape:
    """Type and size of one argument on one call."""

    name: str
    type_name: str
    size: Optional[int]
    number: Optional[float]


@dataclass(frozen=True)
class SampledCall:
    """One sampled call: argument shapes, and the values when they are plain JSON."""

    shapes: tuple
    values: Optional[list]
    kwonly: int = 0


@dataclass(frozen=True)
class ShapeSummary:
    """What was seen for one argument position across calls."""

    name: str
    types: tuple
    size_min: Optional[int]
    size_max: Optional[int]
    num_min: Optional[float]
    num_max: Optional[float]


@dataclass
class BriefResult:
    """What `make_brief` produced."""

    text: str
    forecast: Forecast
    stat: FuncStat
    profile: Profile
    visible: list
    heldout: list
    sampled: int
    files: list


def _json_safe(value: object, depth: int = 0) -> bool:
    if depth > 20:
        return False
    if value is None or type(value) in (bool, int, float, str):
        return True
    if type(value) is list:
        return all(_json_safe(v, depth + 1) for v in value)
    if type(value) is dict:
        return all(type(k) is str and _json_safe(v, depth + 1) for k, v in value.items())
    return False


def describe_arg(name: str, value: object) -> ArgShape:
    """Type name, length (if it has one) and numeric value (if it is a plain number)."""
    size = len(value) if isinstance(value, (str, bytes, list, tuple, dict, set, frozenset)) else None
    number = None
    if type(value) in (int, float):
        try:
            number = float(value)
        except OverflowError:
            number = None
        if number is not None and (number != number or number in (float("inf"), float("-inf"))):
            number = None
    return ArgShape(name, type(value).__name__, size, number)


def _snapshot(frame) -> SampledCall:
    code = frame.f_code
    local = frame.f_locals
    names = list(code.co_varnames[: code.co_argcount])
    values = [local.get(n) for n in names]
    if code.co_flags & _CO_VARARGS:
        extra = local.get(code.co_varnames[code.co_argcount + code.co_kwonlyargcount])
        if isinstance(extra, tuple):
            for i, item in enumerate(extra):
                names.append(f"*args[{i}]")
                values.append(item)
    shapes = tuple(describe_arg(n, v) for n, v in zip(names, values))
    copied = None
    if all(_json_safe(v) for v in values):
        text = json.dumps(values)
        if len(text) <= MAX_JSON_CHARS:
            copied = json.loads(text)
    return SampledCall(shapes, copied, code.co_kwonlyargcount)


def sample_calls(spec: str, stat: FuncStat, args: Sequence[str] = (), paths: Sequence[str] = (),
                 limit: int = 20) -> List[SampledCall]:
    """Run the target again and record the arguments of the first `limit` calls to `stat`."""
    run = prepare(spec, args, paths)
    calls: List[SampledCall] = []

    def hook(frame, event, arg):
        if event != "call":
            return
        code = frame.f_code
        if (code.co_name == stat.name and code.co_firstlineno == stat.lineno
                and code.co_filename == stat.filename):
            calls.append(_snapshot(frame))
            if len(calls) >= limit:
                sys.setprofile(None)

    with contextlib.redirect_stdout(io.StringIO()):
        sys.setprofile(hook)
        try:
            run()
        finally:
            sys.setprofile(None)
    return calls


def summarise_shapes(calls: Sequence[SampledCall]) -> List[ShapeSummary]:
    """Collapse sampled calls into one row per argument position."""
    by_pos: dict = {}
    for call in calls:
        for i, shape in enumerate(call.shapes):
            by_pos.setdefault(i, []).append(shape)
    rows = []
    for i in sorted(by_pos):
        shapes = by_pos[i]
        sizes = [s.size for s in shapes if s.size is not None]
        nums = [s.number for s in shapes if s.number is not None]
        rows.append(ShapeSummary(
            shapes[0].name, tuple(sorted({s.type_name for s in shapes})),
            min(sizes) if sizes else None, max(sizes) if sizes else None,
            min(nums) if nums else None, max(nums) if nums else None))
    return rows


def split_holdout(items: Sequence, every: int = 4) -> tuple:
    """Return (visible, heldout): every `every`-th item is held out.

    With fewer than `every` items but at least two, the last one is held out.
    """
    if every < 2:
        raise ValueError("every must be at least 2")
    idx = {i for i in range(len(items)) if i % every == every - 1}
    if not idx and len(items) >= 2:
        idx = {len(items) - 1}
    visible = [x for i, x in enumerate(items) if i not in idx]
    heldout = [x for i, x in enumerate(items) if i in idx]
    return visible, heldout


def choose_function(profile: Profile, name: Optional[str] = None) -> FuncStat:
    """The function to rewrite: the one named, else the heaviest of your own functions."""
    if name:
        stat = profile.find(name)
        if stat is None:
            raise ValueError(f"no function named {name!r} in the profile")
        if not stat.rewritable:
            raise ValueError(f"{name!r} is built-in or library code and cannot be rewritten")
        return stat
    for stat in profile.stats:
        if stat.rewritable:
            return stat
    raise ValueError("the profile has no function of your own to rewrite")


def _module_name(filename: str) -> str:
    stem = os.path.splitext(os.path.basename(filename))[0]
    return os.path.basename(os.path.dirname(os.path.abspath(filename))) if stem == "__init__" else stem


def _rel_dir(filename: str) -> str:
    directory = os.path.dirname(os.path.abspath(filename))
    try:
        return os.path.relpath(directory) or "."
    except ValueError:
        return directory


def _num(value: Optional[float]) -> str:
    return "-" if value is None else f"{value:g}"


def build_brief(spec: str, profile: Profile, stat: FuncStat, fc: Forecast, boundary_seconds: float,
                threshold: float, shapes: Sequence[ShapeSummary], examples: Sequence[list],
                n_visible: int, n_held: int, program_args: Sequence[str] = (),
                files: Sequence[str] = ("visible_inputs.json", "heldout_inputs.json")) -> str:
    """Compose the brief as Markdown."""
    old_mod = _module_name(stat.filename)
    need = required_speedup(fc.share, threshold, fc.calls, boundary_seconds, profile.total_seconds)
    arg_text = "".join(f" {a}" for a in program_args)
    extra_args = "".join(f" --program-arg {a}" for a in program_args)
    out = [
        f"# Rewrite brief: `{stat.name}`",
        "",
        f"Made by worth-rewriting from one profile run of `{spec}{arg_text}`. Every figure is an "
        "estimate from that run.",
        "",
        f"Verdict: **{fc.verdict}**. {fc.reason}.",
        "",
        "## 1. The function",
        f"- `{stat.name}` at {stat.location}",
        f"- Own time {fmt_seconds(stat.own_time)} ({fmt_pct(stat.own_share)} of profiled time)",
        f"- Time with callees {fmt_seconds(stat.total_time)} ({fmt_pct(stat.total_share)})",
        f"- Calls {stat.calls}",
        "",
        "## 2. Callers",
    ]
    if stat.callers:
        out.append(markdown_table(["caller", "calls", "time caused"], [
            [f"`{e.key}`", e.calls, fmt_seconds(e.seconds)] for e in stat.callers]))
    else:
        out.append("No caller was recorded (it is the entry point or was called from outside the profile).")
    out += ["", "## 3. Argument shapes", f"From the first {n_visible + n_held} calls; {n_held} were set aside (see step 6)."]
    if shapes:
        out.append(markdown_table(["argument", "types", "size range", "value range"], [
            [f"`{s.name}`", ", ".join(s.types), f"{_num(s.size_min)} to {_num(s.size_max)}",
             f"{_num(s.num_min)} to {_num(s.num_max)}"] for s in shapes]))
    else:
        out.append("No call was sampled.")
    for ex in examples[:2]:
        text = json.dumps(ex)
        out.append(f"- Example call: `{stat.name}(*{text if len(text) <= 100 else text[:97] + '...'})`")
    out += [
        "",
        "## 4. Forecast",
        f"Ceiling first: if `{stat.name}` took zero time the whole program could get at most "
        f"{fmt_x(fc.ceiling)} faster.",
        "",
        markdown_table(
            [f"{fc.basis} share", "crossings", f"gain at {fc.speedup:g}x", "boundary cost per call",
             "gain with boundary"],
            [[fmt_pct(fc.share), fc.calls, fmt_x(fc.gain_no_boundary), fmt_ns(boundary_seconds),
              fmt_x(fc.gain)]]),
    ]
    if fc.next_candidate is not None:
        out.append(f"\nThe boundary cost is what sinks this function. Consider its caller `{fc.next_candidate}` "
                   f"instead: rewritten with everything below it the forecast is {fmt_x(fc.next_gain)}.")
    out += [
        "",
        "## 5. Procedure",
        f"1. Read only `{stat.name}` and the callers in section 2. Change nothing else.",
        f"2. Write the replacement as a callable with the same parameters and the same return value, "
        f"in a new module (for example `{old_mod}_new`). It must also leave its arguments in the same "
        "state and raise the same kind of exception on the same inputs.",
        "3. Expect the check to try edge cases you were not shown: empty and shrunk containers, "
        "containers longer than recorded, 0, 1 and -1, and for floats negative zero, infinities and "
        "not-a-number. Very large integers are tried too when `check` runs with `--big-ints`.",
        f"4. Equivalence check. Run `worth-rewriting check {old_mod}:{stat.name} {old_mod}_new:{stat.name} "
        f"--inputs {files[0]} {files[1]} --program {spec}{extra_args} --path {_rel_dir(stat.filename)}`. "
        "It must print EQUIVALENT. If any output differs, no timing is reported and the rewrite is rejected.",
    ]
    if need is None:
        gate = (f"5. Timing gate. At this share, no kernel speed brings the forecast up to "
                f"{fmt_x(threshold)}, so a rewrite of this function alone cannot meet the gate.")
    else:
        gate = (f"5. Timing gate. At this share and crossing count the forecast reaches {fmt_x(threshold)} "
                f"only if the new code is at least {fmt_x(need)} faster per call. The measured whole-program "
                f"gain must reach {fmt_x(threshold)} and sit outside the noise band `check` prints "
                f"(floor {fmt_pct(NOISE_FLOOR)}).")
    out += [
        gate,
        f"6. Do not open `{files[1]}`. Those calls were held back so the rewrite is not fitted to every "
        "example shown; the person running `check` replays them.",
        "7. Report the exact output of step 4, then the timing lines, including any gain marked unproven.",
        "",
    ]
    return "\n".join(out)


def make_brief(spec: str, function: Optional[str] = None, args: Sequence[str] = (),
               paths: Sequence[str] = (), speedup: float = DEFAULT_SPEEDUP,
               threshold: float = DEFAULT_THRESHOLD, boundary_seconds: float = 0.0,
               basis: str = "own", sample_limit: int = 20, out_dir: Optional[str] = None,
               holdout_every: int = 4) -> BriefResult:
    """Profile the target, pick a function, forecast, sample its calls and write the brief."""
    profile = run_profile(spec, args, paths)
    stat = choose_function(profile, function)
    fc = forecast_function(profile, stat, speedup, boundary_seconds, threshold, basis)
    calls = sample_calls(spec, stat, args, paths, sample_limit)
    seen, held = split_holdout(calls, holdout_every)
    visible = [c.values for c in seen if c.values is not None]
    heldout = [c.values for c in held if c.values is not None]
    names = ("visible_inputs.json", "heldout_inputs.json")
    shown = tuple(os.path.join(out_dir, n) for n in names) if out_dir is not None else names
    text = build_brief(spec, profile, stat, fc, boundary_seconds, threshold, summarise_shapes(seen),
                       visible, len(seen), len(held), args, shown)
    if any(c.kwonly for c in calls):
        text += "\nNote: keyword-only parameters are not recorded, so replayed inputs cover positional arguments only.\n"
    files: list = []
    if out_dir is not None:
        os.makedirs(out_dir, exist_ok=True)
        for name, content in (("REWRITE_BRIEF.md", text),
                              ("visible_inputs.json", json.dumps(visible, sort_keys=True)),
                              ("heldout_inputs.json", json.dumps(heldout, sort_keys=True))):
            with open(os.path.join(out_dir, name), "w", encoding="utf-8") as fh:
                fh.write(content)
            files.append(name)
    return BriefResult(text, fc, stat, profile, visible, heldout, len(calls), files)
