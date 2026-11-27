"""Run your own target under cProfile and rank its functions.

A target is either a script path (run with runpy, as `python script.py` would
run it) or `module:function` (called with the arguments you give; each argument
is read as a Python literal when it parses as one, otherwise kept as text).

Which share is which: every figure divides by one number, the sum of the own
times of all functions the profiler saw (`Profile.total_seconds`).
`own_share` is a function's own time over that sum; `total_share` is its time
including everything it calls over that sum.

Limits to know before trusting a number:

* cProfile is a deterministic profiler. It adds a small cost to every call, so
  code made of many tiny calls looks heavier than it really is.
* It keeps one set of figures for the process. It cannot show other threads
  separately, and its per-function times come from one clock. The CPU clock we
  read is process-wide and is only used for the wall-versus-CPU comparison in
  `waiting.py`.
"""
from __future__ import annotations

import ast
import cProfile
import contextlib
import importlib
import io
import os
import pstats
import runpy
import sys
import sysconfig
import time
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence


class TargetError(Exception):
    """Raised when a target cannot be found, imported or understood."""


@dataclass(frozen=True)
class Edge:
    """One caller of a function: how often it called, and the time it caused."""

    key: str
    calls: int
    seconds: float          # own time of the callee on behalf of this caller
    total_seconds: float = 0.0  # time including the callee's callees


@dataclass(frozen=True)
class FuncStat:
    """Aggregated figures for one function seen by the profiler."""

    key: str
    name: str
    filename: str
    lineno: int
    calls: int              # every call, recursive ones included
    primitive_calls: int    # calls not made by the function itself
    own_time: float
    total_time: float
    own_share: float
    total_share: float
    callers: tuple = ()
    rewritable: bool = True

    @property
    def location(self) -> str:
        """`file.py:line`, or `built-in` for functions without Python source."""
        if self.filename == "~":
            return "built-in"
        return f"{os.path.basename(self.filename)}:{self.lineno}"


@dataclass
class Profile:
    """The result of one profiled run."""

    target: str
    wall_seconds: float
    cpu_seconds: float
    total_seconds: float
    stats: list
    _index: dict = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        self._index = {s.key: s for s in self.stats}

    @property
    def by_key(self) -> dict:
        """Map from stat key to FuncStat."""
        return self._index

    def ranked(self, rewritable_only: bool = False) -> list:
        """Functions by own time, heaviest first."""
        return [s for s in self.stats if s.rewritable or not rewritable_only]

    def find(self, name: str) -> Optional[FuncStat]:
        """Look a function up by key, else by plain name (heaviest match wins)."""
        if name in self._index:
            return self._index[name]
        for stat in self.stats:
            if stat.name == name:
                return stat
        return None


# ---------------------------------------------------------------- targets

def parse_arg(text: str) -> object:
    """Read an argument as a Python literal if it is one, else keep the text."""
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return text


def parse_target(spec: str) -> tuple:
    """Return (kind, where, function) for a script path or `module:function`."""
    if spec.endswith(".py") or os.path.isfile(spec):
        return "script", spec, None
    module, sep, func = spec.partition(":")
    if sep and module and func:
        return "function", module, func
    raise TargetError(f"expected a script path or module:function, got {spec!r}")


def _add_path(path: str) -> None:
    absolute = os.path.abspath(path)
    if absolute not in sys.path:
        sys.path.insert(0, absolute)


def load_callable(spec: str, paths: Sequence[str] = ()) -> Callable:
    """Import `module:function` (the function may be dotted) and return it."""
    for path in paths:
        _add_path(path)
    module_name, sep, attr = spec.partition(":")
    if not sep or not module_name or not attr:
        raise TargetError(f"expected module:function, got {spec!r}")
    importlib.invalidate_caches()
    try:
        obj = importlib.import_module(module_name)
    except ImportError as exc:
        raise TargetError(f"cannot import {module_name!r}: {exc}") from exc
    for part in attr.split("."):
        try:
            obj = getattr(obj, part)
        except AttributeError as exc:
            raise TargetError(f"{module_name!r} has no {attr!r}") from exc
    if not callable(obj):
        raise TargetError(f"{spec!r} is not callable")
    return obj


def prepare(spec: str, args: Sequence[str] = (), paths: Sequence[str] = ()) -> Callable[[], None]:
    """Return a no-argument function that runs the target once.

    Imports and path changes happen here, outside any timing or profiling.
    """
    kind, where, _ = parse_target(spec)
    for path in paths:
        _add_path(path)
    if kind == "script":
        if not os.path.isfile(where):
            raise TargetError(f"no such script: {where}")
        script = os.path.abspath(where)
        _add_path(os.path.dirname(script))
        argv = [script] + [str(a) for a in args]

        def run_script() -> None:
            saved = sys.argv
            sys.argv = argv
            try:
                runpy.run_path(script, run_name="__main__")
            except SystemExit:
                pass
            finally:
                sys.argv = saved

        return run_script
    func = load_callable(spec)
    values = [parse_arg(a) for a in args]

    def run_function() -> None:
        func(*values)

    return run_function


# -------------------------------------------------------------- aggregation

_THIS_FILE = os.path.normcase(os.path.abspath(__file__))


def _library_roots() -> tuple:
    paths = sysconfig.get_paths()
    roots = {os.path.realpath(paths[k]) for k in ("stdlib", "platstdlib") if paths.get(k)}
    return tuple(sorted(roots))


_LIB_ROOTS = _library_roots()


def _is_library(filename: str) -> bool:
    real = os.path.realpath(filename)
    parts = real.split(os.sep)
    if "site-packages" in parts or "dist-packages" in parts:
        return True
    return any(real == r or real.startswith(r + os.sep) for r in _LIB_ROOTS)


def _rewritable(filename: str, funcname: str) -> bool:
    if filename == "~" or filename.startswith("<") or funcname.startswith("<"):
        return False
    return not _is_library(filename)


def _is_scaffold(label: tuple) -> bool:
    """True for frames that belong to this tool or to runpy, not to the target."""
    filename, _, funcname = label
    if "_lsprof.Profiler" in funcname or filename == "<frozen runpy>":
        return True
    if filename == "~" or filename.startswith("<"):
        return False
    norm = os.path.normcase(os.path.abspath(filename))
    runpy_file = getattr(runpy, "__file__", None)
    if runpy_file and norm == os.path.normcase(os.path.abspath(runpy_file)):
        return True
    return norm == _THIS_FILE


def _short_key(label: tuple) -> str:
    filename, lineno, funcname = label
    if filename == "~":
        return funcname
    return f"{os.path.basename(filename)}:{lineno}({funcname})"


def _make_keys(labels: Sequence[tuple]) -> dict:
    groups: dict = {}
    for label in labels:
        groups.setdefault(_short_key(label), []).append(label)
    keys = {}
    for short, group in groups.items():
        for label in group:
            keys[label] = short if len(group) == 1 else f"{label[0]}:{label[1]}({label[2]})"
    return keys


def profile_from_raw(spec: str, raw: dict, wall: float, cpu: float) -> Profile:
    """Aggregate a pstats `stats` dict into a Profile."""
    kept = {label: v for label, v in raw.items() if not _is_scaffold(label)}
    total = sum(v[2] for v in kept.values())
    keys = _make_keys(list(kept))
    stats = []
    for label, (cc, nc, tt, ct, callers) in kept.items():
        edges = []
        for caller_label, val in callers.items():
            if caller_label not in keys:
                continue
            if isinstance(val, tuple):
                edges.append(Edge(keys[caller_label], int(val[0]), float(val[2]), float(val[3])))
            else:
                edges.append(Edge(keys[caller_label], int(val), 0.0, 0.0))
        edges.sort(key=lambda e: (-e.calls, e.key))
        stats.append(FuncStat(
            key=keys[label], name=label[2], filename=label[0], lineno=label[1],
            calls=int(nc), primitive_calls=int(cc), own_time=float(tt), total_time=float(ct),
            own_share=(tt / total) if total > 0 else 0.0,
            total_share=min(1.0, ct / total) if total > 0 else 0.0,
            callers=tuple(edges), rewritable=_rewritable(label[0], label[2]),
        ))
    stats.sort(key=lambda s: (-s.own_time, s.key))
    return Profile(spec, wall, cpu, total, stats)


def run_profile(spec: str, args: Sequence[str] = (), paths: Sequence[str] = (),
                quiet: bool = True) -> Profile:
    """Profile one run of the target and return per-function figures.

    The target's own output is discarded unless `quiet` is False.
    """
    run = prepare(spec, args, paths)
    prof = cProfile.Profile()
    sink = io.StringIO()
    ctx = contextlib.redirect_stdout(sink) if quiet else contextlib.nullcontext()
    with ctx:
        cpu_start = time.process_time()
        wall_start = time.perf_counter()
        prof.enable()
        try:
            run()
        finally:
            prof.disable()
        wall = time.perf_counter() - wall_start
        cpu = time.process_time() - cpu_start
    raw = pstats.Stats(prof, stream=io.StringIO()).stats
    return profile_from_raw(spec, raw, wall, cpu)


def synthetic_profile(entries: Sequence[tuple], wall: Optional[float] = None,
                      cpu: Optional[float] = None, target: str = "synthetic") -> Profile:
    """Build a Profile from hand-written numbers (used by tests and examples).

    Each entry is (name, calls, own_seconds[, total_seconds[, callers]]) where
    callers is a list of (caller_name, calls). A name starting with `<` is a
    built-in, as in `<built-in method time.sleep>`.
    """
    total = sum(float(e[2]) for e in entries)
    stats = []
    for entry in entries:
        name, calls, own = entry[0], int(entry[1]), float(entry[2])
        tot = float(entry[3]) if len(entry) > 3 and entry[3] is not None else own
        callers = list(entry[4]) if len(entry) > 4 and entry[4] else []
        call_sum = sum(c for _, c in callers) or 1
        edges = tuple(
            Edge(caller, int(c), own * c / call_sum, tot * c / call_sum)
            for caller, c in sorted(callers, key=lambda x: (-x[1], x[0]))
        )
        builtin = name.startswith("<")
        stats.append(FuncStat(
            key=name, name=name, filename="~" if builtin else f"{name}.py", lineno=0 if builtin else 1,
            calls=calls, primitive_calls=calls, own_time=own, total_time=tot,
            own_share=own / total if total > 0 else 0.0,
            total_share=min(1.0, tot / total) if total > 0 else 0.0,
            callers=edges, rewritable=not builtin,
        ))
    stats.sort(key=lambda s: (-s.own_time, s.key))
    return Profile(target, total if wall is None else wall, total if cpu is None else cpu, total, stats)
