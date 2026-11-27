"""Recorded inputs and generated edge cases for the equivalence check.

An input is the list of positional arguments for one call. Recorded inputs
come from JSON files holding an array of such lists (the brief writes them).
Edge cases are derived from the recorded ones, one argument changed at a time:
empty and shrunk containers, containers longer than recorded, zero and
negative numbers, optionally very large integers, and for floats the awkward
values (negative zero, infinities, not-a-number).
"""
from __future__ import annotations

import json
import os
import random
from typing import List, Sequence


class CheckError(Exception):
    """Raised when a check cannot run (bad inputs, function not found)."""


class InputsError(CheckError, ValueError):
    """Raised when an inputs file is not an array of argument lists."""


def load_inputs(paths: Sequence[str]) -> List[list]:
    """Read argument lists from one or more JSON files."""
    out: List[list] = []
    for path in paths:
        name = os.path.basename(path)
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except OSError as exc:
            raise InputsError(f"cannot read {name}: {exc}") from exc
        except ValueError as exc:
            raise InputsError(f"{name} is not valid JSON: {exc}") from exc
        if not isinstance(data, list):
            raise InputsError(f"{name}: expected a JSON array of argument lists")
        for i, item in enumerate(data):
            if not isinstance(item, list):
                raise InputsError(f"{name}: item {i} is not a list of arguments")
            out.append(item)
    return out


def _variants(value: object, rng: random.Random, max_len: int, big_ints: bool) -> list:
    """Edge-case replacements for one argument."""
    if isinstance(value, bool):
        return [not value]
    if isinstance(value, int):
        out = [0, 1, -1]
        if big_ints:
            out += [2 ** 31, 2 ** 63]
        return out
    if isinstance(value, float):
        return [0.0, -0.0, float("inf"), float("-inf"), float("nan"), 1e-300]
    if isinstance(value, str):
        out = ["", " "]
        if len(value) > 1:
            out.append(value[: len(value) // 2])
        if 0 < len(value) and len(value) * 2 <= max_len:
            out.append(value + value)
        return out
    if isinstance(value, list):
        out = [[]]
        if len(value) > 1:
            out.append(value[:1])
            a = rng.randrange(len(value))
            b = rng.randrange(a, len(value) + 1)
            out.append(value[a:b])
            out.append(value[::-1])
        if len(value) > 2:
            out.append(value[: len(value) // 2])
        if 0 < len(value) and len(value) * 2 <= max_len:
            out.append(value + value)
        return out
    if isinstance(value, dict):
        items = list(value.items())
        out = [{}]
        if len(items) > 1:
            out.append(dict(items[: len(items) // 2]))
        return out
    return []


def edge_variants(recorded: Sequence[Sequence], rng: random.Random, max_edge: int = 200,
                  max_len: int = 2000, big_ints: bool = False) -> List[list]:
    """Generate edge-case inputs from recorded ones; the same rng state gives the same list.

    At most `max_edge` are returned. Containers are only doubled while the
    result stays at or under `max_len` items, so a slow original stays usable.
    Very large integers (2**31, 2**63) are added only with `big_ints`, because
    a function that loops on its integer argument would not finish.
    """
    seen = {repr(list(a)) for a in recorded}
    out: List[list] = []
    for args in recorded:
        for i, value in enumerate(args):
            for replacement in _variants(value, rng, max_len, big_ints):
                cand = list(args)
                cand[i] = replacement
                key = repr(cand)
                if key in seen:
                    continue
                seen.add(key)
                out.append(cand)
    if len(out) > max_edge:
        keep = sorted(rng.sample(range(len(out)), max_edge))
        out = [out[i] for i in keep]
    return out
