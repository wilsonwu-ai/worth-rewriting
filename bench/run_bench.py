"""Bench: forecast four planted workloads, then compare a forecast with a measured fix.

Run from the repo root:  python3 bench/run_bench.py   (add --quick for a fast pass)
Prints one markdown block and nothing else.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # noqa: E401,E702

import argparse
import platform
import random

from bench import workloads
from worth_rewriting.boundary import BoundaryUnavailable, measure_boundary
from worth_rewriting.check import run_check
from worth_rewriting.forecast import forecast_profile
from worth_rewriting.profiler import run_profile
from worth_rewriting.render import fmt_ns, fmt_pct, fmt_x, markdown_table
from worth_rewriting.waiting import analyse

ROOT = pathlib.Path(__file__).resolve().parent.parent
SEED = 7
SPEEDUP = 10.0


def forecast_workloads(seed: int, quick: bool, boundary_seconds: float) -> list:
    """Profile each workload and pick its designated function (or the top one)."""
    out = []
    for label, fn, designated in workloads.WORKLOADS:
        size = workloads.SIZES[fn][1 if quick else 0]
        profile = run_profile(f"bench.workloads:{fn}", [str(seed), str(size)], [str(ROOT)])
        rows = forecast_profile(profile, SPEEDUP, boundary_seconds)
        pick, rank = rows[0], 1
        if designated:
            for i, row in enumerate(rows, start=1):
                if row.name == designated:
                    pick, rank = row, i
                    break
        out.append((label, pick, rank, profile))
    return out


def planted_fix(seed: int, quick: bool):
    """Replace count_pairs with its plain Python fix and measure the whole program."""
    size = workloads.SIZES["hot_spot"][1 if quick else 0]
    inputs = [[list(random.Random(seed + i).randbytes(size)), 255] for i in range(3)]
    return run_check(
        "bench.workloads:count_pairs", "bench.workloads:count_pairs_fast", inputs,
        program="bench.workloads:hot_spot", program_args=[str(seed), str(size)], paths=[str(ROOT)],
        rounds=3 if quick else 7, program_rounds=3 if quick else 5, seed=seed)


def build_report(seed: int, quick: bool) -> str:
    """Return the whole markdown block."""
    try:
        boundary = measure_boundary(5000 if quick else 20000, 5 if quick else 7).seconds
        boundary_known = True
    except BoundaryUnavailable:
        boundary, boundary_known = 0.0, False
    results = forecast_workloads(seed, quick, boundary)
    rows = [[label, f"`{f.name}`", rank, fmt_pct(f.share), fmt_x(f.ceiling), fmt_x(f.gain_no_boundary),
             fmt_x(f.gain), f.verdict] for label, f, rank, _ in results]
    head = ["workload", "function", "rank", "own share", "ceiling", f"forecast at {SPEEDUP:g}x, no boundary",
            f"forecast at {SPEEDUP:g}x, with boundary", "verdict"]
    by_label = {label: (f, profile) for label, f, _, profile in results}

    fix = planted_fix(seed, quick)
    table2 = None
    sentence4 = "The planted fix gave a different answer on some input, so no gain is reported."
    if fix.equivalent and fix.program is not None and fix.forecast_gain is not None:
        k, p = fix.kernel, fix.program
        table2 = markdown_table(
            ["old function share", "measured kernel speedup", "forecast from it", "measured whole-program gain",
             "A/A drift", "noise band"],
            [[fmt_pct(fix.share), fmt_x(k.speedup), fmt_x(fix.forecast_gain), fmt_x(p.speedup),
              fmt_pct(p.aa_drift), fmt_pct(p.noise_band)]])
        state = "outside" if p.proven else "inside"
        sentence4 = (f"After a plain Python fix that matched the original on {fix.n_recorded} recorded inputs and "
                     f"{fix.n_edge} generated edge cases, the forecast from the measured kernel speedup of "
                     f"{fmt_x(k.speedup)} was {fmt_x(fix.forecast_gain)}, and the measured whole-program gain was "
                     f"{fmt_x(p.speedup)}, {state} the noise band.")

    hot, _ = by_label["hot spot"]
    chatty, _ = by_label["chatty"]
    _, wait_profile = by_label["waiting"]
    wait = analyse(wait_profile)
    s1 = (f"In the hot spot workload, `{hot.name}` holds {fmt_pct(hot.share)} of own time, so the ceiling is "
          f"{fmt_x(hot.ceiling)} and the forecast at {SPEEDUP:g}x with boundary cost is {fmt_x(hot.gain)} "
          f"({hot.verdict}).")
    if boundary_known:
        s2 = (f"In the chatty workload, `{chatty.name}` is called {chatty.calls} times at a measured boundary cost of "
              f"{fmt_ns(boundary)} per call, which moves the forecast at {SPEEDUP:g}x from "
              f"{fmt_x(chatty.gain_no_boundary)} to {fmt_x(chatty.gain)} ({chatty.verdict}).")
    else:
        s2 = ("No C library could be loaded here, so the boundary cost was left out and the chatty "
              "workload shows no boundary effect.")
    s3 = (f"The waiting workload spends {fmt_pct(wait.wait_share)} of profiled time in known blocking calls "
          f"and its top row gets the verdict {by_label['waiting'][0].verdict}.")
    parts = [markdown_table(head, rows), ""]
    if table2 is not None:
        parts += [table2, ""]
    parts += [" ".join([s1, s2, s3, sentence4]), "",
              f"Measured with python3 bench/run_bench.py, Python {platform.python_version()}, {platform.machine()}."]
    return "\n".join(parts)


def main(argv=None) -> int:
    """Print the markdown block; `--quick` runs smaller sizes."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--quick", action="store_true", help="smaller sizes, a few seconds")
    ap.add_argument("--seed", type=int, default=SEED)
    args = ap.parse_args(argv)
    print(build_report(args.seed, args.quick))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
