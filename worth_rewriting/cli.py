"""Command line: profile, forecast, brief, check, boundary.

Put options before the target's own arguments, or after them separated by `--`.
Exit codes: 0 success, 1 the check found a difference, 2 usage or runtime error.
"""
from __future__ import annotations

import argparse
import os
import sys
from typing import Optional, Sequence

from . import __version__
from .boundary import BoundaryUnavailable, measure_boundary, resolve
from .brief import make_brief
from .check import format_report, run_check
from .forecast import DEFAULT_SPEEDUP, DEFAULT_THRESHOLD, forecast_profile
from .inputs import load_inputs
from .profiler import run_profile
from .render import fmt_x
from .report import format_boundary, format_forecast, format_profile, format_waiting
from .waiting import analyse


def _paths(args: argparse.Namespace) -> list:
    return [os.getcwd()] + list(args.path or [])


def _add_target(p: argparse.ArgumentParser) -> None:
    p.add_argument("target", help="a script path, or module:function")
    p.add_argument("args", nargs="*", help="arguments for the target (module:function: read as Python literals)")
    p.add_argument("--path", action="append", metavar="DIR", help="extra folder to import from (repeatable)")


def _add_forecast_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--speedup", type=float, default=DEFAULT_SPEEDUP, help="kernel speedup to assume (default 10)")
    p.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD,
                   help="worth it only if the forecast gain is at least this (default 1.2)")
    p.add_argument("--basis", choices=("own", "total"), default="own",
                   help="share of own time, or of time including callees")
    p.add_argument("--boundary-ns", type=float, default=None,
                   help="cost of one foreign call in nanoseconds; measured with ctypes if omitted")


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser with every subcommand."""
    parser = argparse.ArgumentParser(
        prog="worth-rewriting",
        description="Forecast the whole-program speedup of a rewrite, then measure the real gain.")
    parser.add_argument("--version", action="version", version=f"worth-rewriting {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="command")

    p = sub.add_parser("profile", help="rank the functions of a target by share of runtime")
    _add_target(p)
    p.add_argument("--top", type=int, default=15, help="rows to show")

    p = sub.add_parser("forecast", help="Amdahl ceiling, gain with boundary cost, and a verdict per function")
    _add_target(p)
    _add_forecast_options(p)
    p.add_argument("--top", type=int, default=10, help="rows to show")
    p.add_argument("--all", action="store_true", help="include built-in and library functions")

    p = sub.add_parser("brief", help="write REWRITE_BRIEF.md and replay inputs for a coding agent")
    _add_target(p)
    _add_forecast_options(p)
    p.add_argument("--function", default=None, help="function to brief (default: the heaviest of yours)")
    p.add_argument("--out-dir", default="rewrite_brief", help="folder for the brief and input files")
    p.add_argument("--sample-calls", type=int, default=20, help="how many calls to record arguments from")

    p = sub.add_parser("check", help="compare old and new on inputs, then time them next to the forecast")
    p.add_argument("old", help="old implementation, module:function")
    p.add_argument("new", help="new implementation, module:function")
    p.add_argument("--inputs", nargs="+", required=True, metavar="FILE", help="JSON files of argument lists")
    p.add_argument("--program", default=None, help="whole program (script or module:function) to time")
    p.add_argument("--program-arg", action="append", default=[], help="argument for the program (repeatable)")
    p.add_argument("--path", action="append", metavar="DIR", help="extra folder to import from (repeatable)")
    p.add_argument("--tol", type=float, default=0.0, help="float tolerance (default 0: exact)")
    p.add_argument("--rounds", type=int, default=7, help="interleaved timing rounds for the per-call timing")
    p.add_argument("--seed", type=int, default=0, help="seed for the generated edge cases")
    p.add_argument("--share", type=float, default=None, help="share of the old function, instead of profiling")
    p.add_argument("--no-edge-cases", action="store_true", help="compare only the given inputs")
    p.add_argument("--big-ints", action="store_true",
                   help="also try 2**31 and 2**63 for integer arguments (slow if a loop runs that many times)")

    p = sub.add_parser("boundary", help="measure the cost of one ctypes call into libc on this machine")
    p.add_argument("--calls", type=int, default=20000)
    p.add_argument("--repeats", type=int, default=7)
    return parser


def _cmd_profile(a: argparse.Namespace) -> int:
    print(format_profile(run_profile(a.target, a.args, _paths(a)), a.top))
    return 0


def _cmd_forecast(a: argparse.Namespace) -> int:
    profile = run_profile(a.target, a.args, _paths(a))
    seconds, note = resolve(a.boundary_ns)
    rows = forecast_profile(profile, a.speedup, seconds, a.threshold, a.basis, a.top, a.all)
    print(format_forecast(rows, a.speedup, a.threshold, a.basis, note))
    print()
    print(format_waiting(analyse(profile)))
    return 0


def _cmd_brief(a: argparse.Namespace) -> int:
    seconds, note = resolve(a.boundary_ns)
    result = make_brief(a.target, a.function, a.args, _paths(a), a.speedup, a.threshold, seconds,
                        a.basis, a.sample_calls, a.out_dir)
    fc = result.forecast
    print(note)
    print(f"Function: {result.stat.name} ({result.stat.location}), ceiling {fmt_x(fc.ceiling)}, "
          f"forecast {fmt_x(fc.gain)}, verdict: {fc.verdict}.")
    print(f"Sampled {result.sampled} calls: {len(result.visible)} shown, {len(result.heldout)} held out.")
    for name in result.files:
        print(f"Wrote {os.path.join(a.out_dir, name)}")
    return 0


def _cmd_check(a: argparse.Namespace) -> int:
    report = run_check(
        a.old, a.new, load_inputs(a.inputs), program=a.program, program_args=a.program_arg,
        paths=_paths(a), tol=a.tol, rounds=a.rounds, share=a.share,
        edge_cases=not a.no_edge_cases, seed=a.seed, big_ints=a.big_ints)
    print(format_report(report))
    return 0 if report.equivalent else 1


def _cmd_boundary(a: argparse.Namespace) -> int:
    try:
        cost = measure_boundary(a.calls, a.repeats)
    except BoundaryUnavailable as exc:
        print(f"boundary: {exc}", file=sys.stderr)
        return 2
    print(format_boundary(cost))
    return 0


_COMMANDS = {"profile": _cmd_profile, "forecast": _cmd_forecast, "brief": _cmd_brief,
             "check": _cmd_check, "boundary": _cmd_boundary}


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entry point; returns the exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 2
    try:
        return _COMMANDS[args.command](args)
    except Exception as exc:  # report any failure of the target or the tool as one line
        print(f"worth-rewriting: error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
