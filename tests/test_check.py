import contextlib
import importlib
import io
import json
import os
import random
import sys
import tempfile
import unittest

from worth_rewriting import cli
from worth_rewriting.check import (
    CheckError, compare_inputs, format_report, outcome, run_check, same_value)
from worth_rewriting.forecast import amdahl_gain
from worth_rewriting.inputs import InputsError, edge_variants, load_inputs
from worth_rewriting.timing import (
    ARMS, interleave, judge, rotation, summarise, swapped)

_COUNTER = [0]

TOTAL_OLD = "def total(values, bonus):\n    t = 0\n    for v in values:\n        t += v\n    return t + bonus\n"
TOTAL_OK = "def total(values, bonus):\n    return sum(values) + bonus\n"
TOTAL_BUG_EMPTY = ("def total(values, bonus):\n    if not values:\n        return 0\n"
                   "    return sum(values) + bonus\n")
TOTAL_BUG_RECORDED = ("def total(values, bonus):\n    extra = 1 if len(values) == 3 else 0\n"
                      "    return sum(values) + bonus + extra\n")
TOTAL_FITTED = ("LOOKUP = {(1, 2, 3): 16, (5,): 5}\n"
                "def total(values, bonus):\n    return LOOKUP.get(tuple(values), -1)\n")
LOOP_OLD = "def total_to(n):\n    t = 0\n    for i in range(n):\n        t += i\n    return t\n"
LOOP_NEW = "def total_to(n):\n    n = max(n, 0)\n    return n * (n - 1) // 2\n"


class ModuleCase(unittest.TestCase):
    """Writes throwaway modules into a temp folder with names no other test uses."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self._names = []
        sys.path.insert(0, os.path.abspath(self.dir))

    def tearDown(self):
        for name in self._names:
            sys.modules.pop(name, None)
        while os.path.abspath(self.dir) in sys.path:
            sys.path.remove(os.path.abspath(self.dir))
        self._tmp.cleanup()

    def module(self, label, source):
        _COUNTER[0] += 1
        name = f"wrchk{_COUNTER[0]}_{label}"
        with open(os.path.join(self.dir, name + ".py"), "w", encoding="utf-8") as fh:
            fh.write(source)
        self._names.append(name)
        importlib.invalidate_caches()
        return name


class SameValue(unittest.TestCase):
    def test_types_must_match(self):
        self.assertFalse(same_value(1, 1.0))
        self.assertFalse(same_value(True, 1))
        self.assertFalse(same_value([1], (1,)))

    def test_nan_equals_nan_and_negative_zero_differs_from_zero(self):
        self.assertTrue(same_value(float("nan"), float("nan")))
        self.assertFalse(same_value(0.0, -0.0))
        self.assertTrue(same_value(-0.0, -0.0))

    def test_tolerance_allows_small_float_differences_and_signed_zero(self):
        self.assertFalse(same_value(1.0, 1.0 + 1e-12))
        self.assertTrue(same_value(1.0, 1.0 + 1e-12, tol=1e-9))
        self.assertTrue(same_value(0.0, -0.0, tol=1e-9))
        self.assertFalse(same_value(float("inf"), float("-inf"), tol=1e-9))

    def test_containers_compare_element_by_element(self):
        self.assertTrue(same_value({"a": [1, 2.5]}, {"a": [1, 2.5]}))
        self.assertFalse(same_value({"a": [1, 2.5]}, {"a": [1, 2.6]}))
        self.assertFalse(same_value([1, 2], [1, 2, 3]))
        self.assertFalse(same_value({"a": 1}, {"b": 1}))

    def test_outcome_works_on_a_copy_and_records_exceptions(self):
        def grow(xs):
            xs.append(9)
            return len(xs)

        args = [[1, 2]]
        kind, value, after = outcome(grow, args)
        self.assertEqual((kind, value, after), ("value", 3, [[1, 2, 9]]))
        self.assertEqual(args, [[1, 2]])
        self.assertEqual(outcome(lambda: 1 // 0, [])[:2], ("raise", "ZeroDivisionError"))


class EdgeInputs(unittest.TestCase):
    def test_variants_cover_empty_shrunk_longer_and_awkward_floats(self):
        recorded = [[[1, 2, 3, 4, 5, 6, 7, 8], 2.5]]
        out = edge_variants(recorded, random.Random(0))
        reprs = {repr(v) for v in out}
        self.assertIn(repr([[], 2.5]), reprs)
        self.assertIn(repr([[1, 2, 3, 4], 2.5]), reprs)
        self.assertIn(repr([list(range(1, 9)) * 2, 2.5]), reprs)
        for awkward in ("-0.0", "inf", "-inf", "nan"):
            self.assertIn(repr([[1, 2, 3, 4, 5, 6, 7, 8], float(awkward)]), reprs)

    def test_the_same_seed_gives_the_same_list_and_seeds_can_differ(self):
        recorded = [[list(range(40)), 1.5]]
        a = edge_variants(recorded, random.Random(3))
        b = edge_variants(recorded, random.Random(3))
        self.assertEqual(repr(a), repr(b))
        distinct = {repr(edge_variants(recorded, random.Random(s))) for s in range(10)}
        self.assertGreater(len(distinct), 1)

    def test_very_large_integers_only_when_asked(self):
        plain = {repr(v) for v in edge_variants([[7]], random.Random(0))}
        big = {repr(v) for v in edge_variants([[7]], random.Random(0), big_ints=True)}
        self.assertNotIn(repr([2 ** 31]), plain)
        self.assertIn(repr([2 ** 31]), big)
        self.assertIn(repr([0]), plain)
        self.assertIn(repr([-1]), plain)

    def test_containers_are_not_doubled_past_the_length_cap(self):
        under = edge_variants([[list(range(900))]], random.Random(0), max_len=2000)
        over = edge_variants([[list(range(1500))]], random.Random(0), max_len=2000)
        self.assertIn(1800, [len(v[0]) for v in under])
        self.assertNotIn(3000, [len(v[0]) for v in over])

    def test_the_total_number_of_edge_cases_is_capped(self):
        out = edge_variants([[list(range(20)), 1.5, "abc"]], random.Random(0), max_edge=3)
        self.assertEqual(len(out), 3)

    def test_recorded_inputs_are_not_repeated_as_edge_cases(self):
        out = edge_variants([[[], 0]], random.Random(0))
        self.assertNotIn([[], 0], out)


class InputFiles(unittest.TestCase):
    def _write(self, tmp, name, text):
        path = os.path.join(tmp, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def test_valid_files_are_concatenated(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = self._write(tmp, "a.json", "[[1, 2], [3, 4]]")
            b = self._write(tmp, "b.json", "[[5, 6]]")
            self.assertEqual(load_inputs([a, b]), [[1, 2], [3, 4], [5, 6]])

    def test_bad_files_raise_inputs_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            for text in ("not json", '{"a": 1}', "[1, 2]"):
                path = self._write(tmp, "bad.json", text)
                with self.assertRaises(InputsError):
                    load_inputs([path])
            with self.assertRaises(InputsError):
                load_inputs([os.path.join(tmp, "missing.json")])


class Equivalence(ModuleCase):
    def check(self, old_src, new_src, inputs, **kw):
        old = self.module("old", old_src)
        new = self.module("new", new_src)
        kw.setdefault("rounds", 3)
        return run_check(f"{old}:{self._fn(old_src)}", f"{new}:{self._fn(new_src)}", inputs,
                         paths=[self.dir], **kw)

    @staticmethod
    def _fn(src):
        return src.split("def ", 1)[1].split("(", 1)[0]

    INPUTS = [[[1, 2, 3], 10], [[5], 0]]

    def test_an_equivalent_rewrite_passes(self):
        report = self.check(TOTAL_OLD, TOTAL_OK, self.INPUTS)
        self.assertTrue(report.equivalent)
        self.assertEqual(report.n_recorded, 2)
        self.assertGreater(report.n_edge, 0)
        self.assertIsNotNone(report.kernel)

    def test_a_rewrite_that_is_wrong_on_a_recorded_input_is_caught(self):
        report = self.check(TOTAL_OLD, TOTAL_BUG_RECORDED, self.INPUTS)
        self.assertFalse(report.equivalent)
        self.assertEqual(report.mismatches[0].origin, "recorded")
        self.assertIsNone(report.kernel)   # no gain is reported for a wrong answer
        text = format_report(report)
        self.assertIn("NOT EQUIVALENT", text)
        self.assertIn("No gain is reported", text)
        self.assertNotIn("measured gain", text)

    def test_a_bug_on_empty_input_is_found_only_by_the_generated_edge_cases(self):
        with_edges = self.check(TOTAL_OLD, TOTAL_BUG_EMPTY, self.INPUTS)
        self.assertFalse(with_edges.equivalent)
        self.assertEqual({m.origin for m in with_edges.mismatches}, {"edge"})
        without = self.check(TOTAL_OLD, TOTAL_BUG_EMPTY, self.INPUTS, edge_cases=False)
        self.assertTrue(without.equivalent)

    def test_a_rewrite_fitted_to_the_shown_inputs_fails_on_the_held_out_ones(self):
        shown = [[[1, 2, 3], 10], [[5], 0]]
        held_out = [[[7, 8], 3]]
        fits_shown = self.check(TOTAL_OLD, TOTAL_FITTED, shown, edge_cases=False)
        self.assertTrue(fits_shown.equivalent)
        replay = self.check(TOTAL_OLD, TOTAL_FITTED, shown + held_out, edge_cases=False)
        self.assertFalse(replay.equivalent)
        self.assertEqual([m.index for m in replay.mismatches], [2])

    def test_changed_arguments_count_as_a_difference(self):
        old = "def f(xs):\n    xs.append(1)\n    return len(xs)\n"
        same = "def f(xs):\n    xs.append(1)\n    return len(xs)\n"
        other = "def f(xs):\n    return len(xs) + 1\n"
        self.assertTrue(self.check(old, same, [[[1, 2]]], edge_cases=False).equivalent)
        self.assertFalse(self.check(old, other, [[[1, 2]]], edge_cases=False).equivalent)

    def test_exceptions_must_match_too(self):
        old = "def f(x):\n    if x < 0:\n        raise ValueError('neg')\n    return x\n"
        same = "def f(x):\n    if x < 0:\n        raise ValueError('different words')\n    return x\n"
        silent = "def f(x):\n    return max(x, 0)\n"
        inputs = [[-1], [2]]
        self.assertTrue(self.check(old, same, inputs, edge_cases=False).equivalent)
        self.assertFalse(self.check(old, silent, inputs, edge_cases=False).equivalent)

    def test_signed_zero_is_caught_exactly_and_allowed_with_a_tolerance(self):
        old = "def f(x):\n    return x * 1.0\n"
        new = "def f(x):\n    return x + 0.0\n"
        self.assertFalse(self.check(old, new, [[2.5]]).equivalent)
        self.assertTrue(self.check(old, new, [[2.5]], tol=1e-9).equivalent)

    def test_an_int_answer_is_not_the_same_as_a_float_answer(self):
        old = "def f(x):\n    return 1\n"
        new = "def f(x):\n    return 1.0\n"
        self.assertFalse(self.check(old, new, [[3]], edge_cases=False).equivalent)

    def test_no_inputs_is_an_error(self):
        with self.assertRaises(CheckError):
            self.check(TOTAL_OLD, TOTAL_OK, [])

    def test_compare_inputs_reports_the_index_and_origin(self):
        found = compare_inputs(lambda x: x, lambda x: x + 1 if x == 5 else x,
                               [("recorded", [1]), ("edge", [5]), ("edge", [6])])
        self.assertEqual([(m.index, m.origin) for m in found], [(1, "edge")])


class Timing(ModuleCase):
    INPUTS = [[20000], [30000]]

    def test_a_real_speedup_is_measured_and_proven(self):
        old = self.module("old", LOOP_OLD)
        new = self.module("new", LOOP_NEW)
        report = run_check(f"{old}:total_to", f"{new}:total_to", self.INPUTS, paths=[self.dir], rounds=5)
        self.assertTrue(report.equivalent)
        self.assertGreater(report.kernel.speedup, 2.0)
        self.assertTrue(report.kernel.proven)
        self.assertIsNone(report.program)

    def test_identical_code_shows_no_large_gain_and_a_noise_floor(self):
        old = self.module("old", LOOP_OLD)
        twin = self.module("twin", LOOP_OLD)
        report = run_check(f"{old}:total_to", f"{twin}:total_to", self.INPUTS, paths=[self.dir], rounds=7)
        self.assertGreater(report.kernel.speedup, 0.5)
        self.assertLess(report.kernel.speedup, 2.0)
        self.assertGreaterEqual(report.kernel.noise_band, 0.05)

    def test_whole_program_gain_is_measured_next_to_the_forecast_and_the_swap_is_undone(self):
        old = self.module("impl", LOOP_OLD)
        new = self.module("fast", LOOP_NEW)
        prog = self.module(
            "prog", f"from {old} import total_to\n\ndef main():\n    for _ in range(5):\n        total_to(40000)\n")
        report = run_check(f"{old}:total_to", f"{new}:total_to", self.INPUTS, program=f"{prog}:main",
                           paths=[self.dir], rounds=3, program_rounds=3)
        self.assertTrue(report.equivalent)
        self.assertGreater(report.program.speedup, 1.5)
        self.assertTrue(0.5 < report.share <= 1.0)
        expected = 1.0 / ((1.0 - report.share) + report.share / report.kernel.speedup)
        self.assertAlmostEqual(report.forecast_gain, expected, places=9)
        self.assertIs(sys.modules[prog].total_to, sys.modules[old].total_to)   # restored
        text = format_report(report)
        self.assertIn("Forecast from share", text)
        self.assertIn("Measured whole-program gain", text)

    def test_a_share_given_by_hand_skips_profiling(self):
        old = self.module("impl", LOOP_OLD)
        new = self.module("fast", LOOP_NEW)
        prog = self.module("prog", f"from {old} import total_to\n\ndef main():\n    total_to(20000)\n")
        report = run_check(f"{old}:total_to", f"{new}:total_to", self.INPUTS, program=f"{prog}:main",
                           paths=[self.dir], rounds=3, program_rounds=3, share=0.4)
        self.assertEqual(report.share, 0.4)
        self.assertAlmostEqual(report.forecast_gain, amdahl_gain(0.4, report.kernel.speedup))


class TimingRules(unittest.TestCase):
    def test_arms_rotate_so_each_goes_first_once_in_three_rounds(self):
        self.assertEqual(rotation(0), ("old", "old again", "new"))
        self.assertEqual(rotation(1), ("old again", "new", "old"))
        self.assertEqual(rotation(3), rotation(0))
        self.assertEqual({rotation(r)[0] for r in range(3)}, set(ARMS))

    def test_interleave_calls_arms_in_the_rotating_order(self):
        calls = []
        runners = {arm: (lambda arm=arm: calls.append(arm) or 1.0) for arm in ARMS}
        samples = interleave(runners, 3)
        self.assertEqual(calls, ["old", "old again", "new", "old again", "new", "old", "new", "old", "old again"])
        self.assertEqual({arm: len(v) for arm, v in samples.items()}, {"old": 3, "old again": 3, "new": 3})

    def test_a_gain_inside_the_noise_band_is_unproven(self):
        self.assertEqual(judge(1.02, 0.01), (0.05, False))
        self.assertEqual(judge(1.5, 0.01), (0.05, True))
        band, proven = judge(1.08, 0.10)    # the A/A drift is wider than the floor
        self.assertAlmostEqual(band, 0.10)
        self.assertFalse(proven)

    def test_summarise_uses_medians(self):
        samples = {"old": [1.0, 1.0, 9.0], "old again": [1.1, 1.1, 1.1], "new": [0.5, 0.5, 0.5]}
        t = summarise(samples)
        self.assertAlmostEqual(t.old, 1.0)
        self.assertAlmostEqual(t.speedup, 2.0)
        self.assertAlmostEqual(t.aa_drift, 0.1)
        self.assertAlmostEqual(t.noise_band, 0.1)
        self.assertTrue(t.proven)
        self.assertEqual(t.rounds, 3)


class Swapping(ModuleCase):
    def test_every_name_bound_to_the_old_function_is_swapped_and_restored(self):
        a = self.module("a", "def f():\n    return 'old'\n")
        b = self.module("b", f"from {a} import f\n")
        __import__(a)
        __import__(b)
        old = sys.modules[a].f
        new = lambda: "new"   # noqa: E731
        with swapped(old, new) as count:
            self.assertGreaterEqual(count, 2)
            self.assertIs(sys.modules[a].f, new)
            self.assertIs(sys.modules[b].f, new)
        self.assertIs(sys.modules[a].f, old)
        self.assertIs(sys.modules[b].f, old)

    def test_a_function_that_lives_in_no_namespace_is_an_error(self):
        with self.assertRaises(CheckError):
            with swapped(lambda: 1, lambda: 2):
                pass


class CheckCommand(ModuleCase):
    def _run(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def _inputs(self):
        path = os.path.join(self.dir, "inputs.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump([[[1, 2, 3], 10], [[5], 0]], fh)
        return path

    def test_equivalent_rewrite_exits_zero(self):
        old = self.module("old", TOTAL_OLD)
        new = self.module("new", TOTAL_OK)
        code, out, _ = self._run(["check", f"{old}:total", f"{new}:total", "--inputs", self._inputs(),
                                  "--path", self.dir, "--rounds", "3"])
        self.assertEqual(code, 0)
        self.assertIn("Equivalence: EQUIVALENT", out)
        self.assertIn("measured gain", out)

    def test_different_answers_exit_one(self):
        old = self.module("old", TOTAL_OLD)
        new = self.module("new", TOTAL_BUG_RECORDED)
        code, out, _ = self._run(["check", f"{old}:total", f"{new}:total", "--inputs", self._inputs(),
                                  "--path", self.dir, "--rounds", "3"])
        self.assertEqual(code, 1)
        self.assertIn("NOT EQUIVALENT", out)

    def test_a_missing_function_exits_two_with_a_message(self):
        old = self.module("old", TOTAL_OLD)
        code, _, err = self._run(["check", f"{old}:total", f"{old}:nope", "--inputs", self._inputs(),
                                  "--path", self.dir])
        self.assertEqual(code, 2)
        self.assertIn("error", err)


if __name__ == "__main__":
    unittest.main()
