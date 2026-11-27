"""Small formatting helpers shared by the CLI, the brief and the bench.

Every measured value is printed through these functions, so the same value
always shows with the same precision wherever it appears.
"""
from __future__ import annotations

import math
from typing import Sequence


def fmt_x(value: float) -> str:
    """Format a speedup factor with two decimals, or `inf` when unbounded."""
    if math.isinf(value):
        return "inf"
    return f"{value:.2f}x"


def fmt_pct(share: float) -> str:
    """Format a share between 0 and 1 as a percentage with one decimal."""
    return f"{100.0 * share:.1f}%"


def fmt_seconds(seconds: float) -> str:
    """Format a duration in s, ms or us, always with three decimals."""
    if seconds >= 1.0:
        return f"{seconds:.3f} s"
    if seconds >= 1e-3:
        return f"{seconds * 1e3:.3f} ms"
    return f"{seconds * 1e6:.3f} us"


def fmt_ns(seconds: float) -> str:
    """Format a duration given in seconds as nanoseconds with one decimal."""
    return f"{seconds * 1e9:.1f} ns"


def text_table(headers: Sequence[str], rows: Sequence[Sequence[object]]) -> str:
    """Render an aligned plain-text table with a dashed rule under the header."""
    cells = [[str(h) for h in headers]] + [[str(c) for c in row] for row in rows]
    widths = [max(len(row[i]) for row in cells) for i in range(len(headers))]
    lines = []
    for n, row in enumerate(cells):
        lines.append("  ".join(c.ljust(widths[i]) for i, c in enumerate(row)).rstrip())
        if n == 0:
            lines.append("  ".join("-" * w for w in widths))
    return "\n".join(lines)


def markdown_table(headers: Sequence[str], rows: Sequence[Sequence[object]]) -> str:
    """Render a GitHub-flavoured markdown table."""
    out = ["| " + " | ".join(str(h) for h in headers) + " |"]
    out.append("|" + "|".join("---" for _ in headers) + "|")
    for row in rows:
        out.append("| " + " | ".join(str(c) for c in row) + " |")
    return "\n".join(out)
