import contextlib
import io
import os
import tempfile
import unittest

from worth_rewriting.profiler import (
    TargetError, load_callable, parse_arg, parse_target, run_profile, synthetic_profile)
from worth_rewriting.report import format_profile

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def fx(name):
    return os.path.join(FIX, name)


class PlantedHotSpot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile = run_profile(fx("fx_hot.py"))

    def test_the_planted_function_ranks_first_among_your_own_code(self):
        self.assertEqual(self.profile.ranked(rewritable_only=True)[0].name, "hot")

    def test_the_planted_function_holds_most_of_the_time(self):
        hot = self.profile.find("hot")
        cold = self.profile.find("cold")
        self.assertGreater(hot.own_share, 0.7)
        self.assertGreater(hot.own_share, 10 * cold.own_share)

    def test_own_shares_add_up_to_one(self):
        self.assertAlmostEqual(sum(s.own_share for s in self.profile.stats), 1.0, places=9)

    def test_time_with_callees_is_never_below_own_time(self):
        for stat in self.profile.stats:
            self.assertGreaterEqual(stat.total_time, stat.own_time - 1e-9)
            self.assertLessEqual(stat.total_share, 1.0)

    def test_main_is_recorded_as_the_caller_of_hot(self):
        hot = self.profile.find("hot")
        self.assertEqual(hot.calls, 1)
        self.assertEqual([e.calls for e in hot.callers], [1])
        self.assertTrue(hot.callers[0].key.endswith("(main)"))

    def test_the_module_frame_and_builtins_cannot_be_rewritten(self):
        modules = [s for s in self.profile.stats if s.name == "<module>"]
        self.assertTrue(modules)
        self.assertFalse(any(s.rewritable for s in modules))
        builtins = [s for s in self.profile.stats if s.filename == "~"]
        self.assertTrue(builtins)
        self.assertFalse(any(s.rewritable for s in builtins))

    def test_the_tool_and_runpy_frames_are_left_out(self):
        for stat in self.profile.stats:
            self.assertNotIn("profiler.py", stat.key)
            self.assertNotIn("runpy", stat.filename)
            self.assertNotIn("_lsprof", stat.name)

    def test_wall_and_cpu_time_are_recorded(self):
        self.assertGreater(self.profile.wall_seconds, 0.0)
        self.assertGreater(self.profile.cpu_seconds, 0.0)
        self.assertGreater(self.profile.total_seconds, 0.0)

    def test_the_table_lists_the_hot_function_on_the_first_row(self):
        text = format_profile(self.profile, top=5)
        rows = text.splitlines()
        # The rule under the header is dashes and spaces only; with one-digit ranks it starts "- ".
        rule = next(i for i, r in enumerate(rows) if "-" in r and set(r) <= {"-", " "})
        first = rows[rule + 1]
        self.assertIn("hot", first)
        self.assertIn("yours", first)


class Targets(unittest.TestCase):
    def test_module_function_target_passes_arguments_as_literals(self):
        profile = run_profile("fx_count:repeat", ["50"], [FIX])
        tiny = profile.find("tiny")
        self.assertEqual(tiny.calls, 50)
        self.assertEqual(sum(e.calls for e in tiny.callers), 50)
        self.assertTrue(tiny.callers[0].key.endswith("(repeat)"))

    def test_script_target_sees_its_own_argv_and_swallows_sys_exit(self):
        sink = io.StringIO()
        with contextlib.redirect_stdout(sink):
            profile = run_profile(fx("fx_argv.py"), ["37"])
        self.assertEqual(profile.find("tick").calls, 37)
        self.assertEqual(sink.getvalue(), "")

    def test_script_output_is_shown_when_quiet_is_off(self):
        sink = io.StringIO()
        with contextlib.redirect_stdout(sink):
            run_profile(fx("fx_argv.py"), ["3"], quiet=False)
        self.assertIn("total 3", sink.getvalue())

    def test_blocking_builtin_is_listed_but_not_rewritable(self):
        profile = run_profile(fx("fx_sleepy.py"))
        sleep = next(s for s in profile.stats if "time.sleep" in s.name)
        self.assertEqual(sleep.filename, "~")
        self.assertFalse(sleep.rewritable)
        self.assertEqual(sleep.calls, 20)

    def test_bad_targets_raise_target_error(self):
        with self.assertRaises(TargetError):
            parse_target("nothing")
        with self.assertRaises(TargetError):
            run_profile("wr_no_such_module_anywhere:f")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(TargetError):
                run_profile(os.path.join(tmp, "missing.py"))
        with self.assertRaises(TargetError):
            load_callable("fx_count:no_such_function", [FIX])

    def test_parse_target_tells_scripts_from_functions(self):
        self.assertEqual(parse_target("a/b.py"), ("script", "a/b.py", None))
        self.assertEqual(parse_target("pkg.mod:fn"), ("function", "pkg.mod", "fn"))

    def test_parse_arg_reads_literals_and_keeps_text(self):
        self.assertEqual(parse_arg("5"), 5)
        self.assertEqual(parse_arg("[1, 2]"), [1, 2])
        self.assertEqual(parse_arg("hello"), "hello")


class SyntheticProfiles(unittest.TestCase):
    def test_shares_come_from_the_numbers_given(self):
        profile = synthetic_profile([("a", 1, 3.0), ("b", 1, 1.0, 4.0, [("a", 2)])])
        a, b = profile.find("a"), profile.find("b")
        self.assertAlmostEqual(a.own_share, 0.75)
        self.assertAlmostEqual(b.own_share, 0.25)
        self.assertEqual(profile.stats[0].name, "a")
        self.assertEqual(b.callers[0].key, "a")
        self.assertAlmostEqual(b.total_share, 1.0)

    def test_find_prefers_key_then_name(self):
        profile = synthetic_profile([("a", 1, 1.0)])
        self.assertIs(profile.find("a"), profile.by_key["a"])
        self.assertIsNone(profile.find("zzz"))


if __name__ == "__main__":
    unittest.main()
