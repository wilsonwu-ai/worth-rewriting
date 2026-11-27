"""Plain-text reports for the CLI: the profile table, the forecast and the waiting summary."""
from __future__ import annotations

from typing import Sequence

from . import waiting
from .render import fmt_ns, fmt_pct, fmt_seconds, fmt_x, text_table


def format_profile(profile, top: int = 15) -> str:
    """Rank functions by own time, each with its calls, times and shares."""
    lines = [
        f"Target: {profile.target}",
        (f"Wall time {fmt_seconds(profile.wall_seconds)}, CPU time {fmt_seconds(profile.cpu_seconds)}, "
         f"profiled own time {fmt_seconds(profile.total_seconds)}."),
        "Own share divides a function's own time by the profiled own time; "
        "total share counts the functions it calls too.",
        "",
    ]
    rows = []
    for rank, stat in enumerate(profile.stats[:top], start=1):
        if waiting.is_wait_stat(stat):
            kind = "waiting"
        elif stat.rewritable:
            kind = "yours"
        else:
            kind = "library"
        rows.append([rank, stat.name, stat.location, stat.calls, fmt_seconds(stat.own_time),
                     fmt_seconds(stat.total_time), fmt_pct(stat.own_share),
                     fmt_pct(stat.total_share), kind])
    lines.append(text_table(
        ["#", "function", "location", "calls", "own", "total", "own share", "total share", "kind"], rows))
    return "\n".join(lines)


def format_forecast(forecasts: Sequence, speedup: float, threshold: float, basis: str,
                    boundary_note: str = "") -> str:
    """Forecast table, with the ceiling stated first and a reason for every row."""
    lines = []
    if forecasts:
        top = forecasts[0]
        lines.append(
            f"Ceiling first: if {top.name} took zero time, the whole program could get at most "
            f"{fmt_x(top.ceiling)} faster ({fmt_pct(top.share)} of {basis} time).")
    else:
        lines.append("No function to forecast.")
    lines.append(f"Assumed kernel speedup {speedup:g}x. Worth-it threshold {fmt_x(threshold)}. "
                 f"Share basis: {basis} time.")
    if boundary_note:
        lines.append(boundary_note)
    lines.append("")
    rows = [[f.name, f.location, fmt_pct(f.share), f.calls, fmt_x(f.ceiling),
             fmt_x(f.gain_no_boundary), fmt_x(f.gain), f.verdict] for f in forecasts]
    lines.append(text_table(
        ["function", "location", f"{basis} share", "calls", "ceiling",
         f"at {speedup:g}x", "with boundary", "verdict"], rows))
    lines.append("")
    lines.append("Reasons, kept for every row:")
    for f in forecasts:
        lines.append(f"- {f.name}: {f.reason}")
        if f.next_candidate is not None:
            lines.append(f"  next candidate: {f.next_candidate}, a caller; rewritten with everything "
                         f"below it the forecast is {fmt_x(f.next_gain)} ({f.next_verdict})")
    return "\n".join(lines)


def format_waiting(report) -> str:
    """Wall versus CPU time and the share of time in known blocking calls."""
    state = "mostly waiting" if report.mostly_waiting else "not mostly waiting"
    lines = [
        (f"Waiting: {fmt_pct(report.wait_share)} of profiled time is inside known blocking calls; "
         f"CPU time is {fmt_pct(report.cpu_to_wall)} of wall time. This run is {state}."),
    ]
    for reason in report.reasons:
        lines.append(f"- {reason}")
    lines.append(f"Assumption: {report.assumption}")
    return "\n".join(lines)


def format_boundary(cost) -> str:
    """Summary of one boundary measurement."""
    return (
        f"One call across the boundary costs {fmt_ns(cost.seconds)} more than a plain Python call "
        f"(median of {len(cost.samples)} repeats of {cost.calls} calls; "
        f"ctypes call {fmt_ns(cost.ctypes_seconds)}, plain call {fmt_ns(cost.python_seconds)}, "
        f"library: {cost.library}).")
