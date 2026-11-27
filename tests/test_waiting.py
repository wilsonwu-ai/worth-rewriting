import os
import unittest

from worth_rewriting.forecast import WAITING_ON_IO, forecast_profile
from worth_rewriting.profiler import run_profile, synthetic_profile
from worth_rewriting.report import format_waiting
from worth_rewriting.waiting import ASSUMPTION, analyse, is_wait_call, wait_fractions

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


class SleepHeavyFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile = run_profile(os.path.join(FIX, "fx_sleepy.py"))
        cls.report = analyse(cls.profile)

    def test_a_sleep_heavy_program_is_flagged_as_waiting(self):
        self.assertTrue(self.report.mostly_waiting)
        self.assertGreater(self.report.wait_share, 0.5)

    def test_cpu_time_sits_far_below_wall_time(self):
        self.assertLess(self.report.cpu_to_wall, 0.5)
        self.assertLess(self.report.cpu_seconds, self.report.wall_seconds)

    def test_the_forecast_gives_the_waiting_verdict_to_sleep_and_its_caller(self):
        rows = {r.name: r for r in forecast_profile(self.profile)}
        self.assertEqual(rows["wait_for_reply"].verdict, WAITING_ON_IO)
        sleep_rows = [r for n, r in rows.items() if "time.sleep" in n]
        self.assertEqual(len(sleep_rows), 1)
        self.assertEqual(sleep_rows[0].verdict, WAITING_ON_IO)

    def test_the_summary_names_its_assumption(self):
        text = format_waiting(self.report)
        self.assertIn("This run is mostly waiting.", text)
        self.assertNotIn("not mostly waiting", text)
        self.assertIn(ASSUMPTION, text)


class ComputeHeavyFixture(unittest.TestCase):
    def test_a_compute_program_has_no_time_in_blocking_calls(self):
        # The CPU-to-wall ratio is left out on purpose: a loaded machine can lower it for a busy program.
        profile = run_profile(os.path.join(FIX, "fx_hot.py"))
        report = analyse(profile)
        self.assertEqual(report.wait_seconds, 0.0)
        self.assertEqual(report.wait_share, 0.0)
        self.assertNotIn("most profiled time is inside known blocking calls", report.reasons)
        self.assertIn("0.0% of profiled time is inside known blocking calls", format_waiting(report))


class Detection(unittest.TestCase):
    def test_known_blocking_calls_are_recognised(self):
        self.assertTrue(is_wait_call("~", "<built-in method time.sleep>"))
        self.assertTrue(is_wait_call("~", "<method 'recv' of '_socket.socket' objects>"))
        self.assertTrue(is_wait_call("~", "<built-in method select.select>"))

    def test_other_calls_and_python_functions_are_not(self):
        self.assertFalse(is_wait_call("~", "<built-in method builtins.sum>"))
        self.assertFalse(is_wait_call("mine.py", "time.sleep"))

    def test_waiting_passes_up_through_the_call_graph(self):
        profile = synthetic_profile([
            ("<built-in method time.sleep>", 10, 0.9, 0.9, [("B", 10)]),
            ("B", 10, 0.02, 0.92, [("A", 10)]),
            ("A", 1, 0.01, 0.93),
            ("C", 1, 0.07, 0.07),
        ])
        fracs = wait_fractions(profile)
        self.assertAlmostEqual(fracs["B"], 0.9 / 0.92)
        self.assertAlmostEqual(fracs["A"], 0.9 / 0.93)
        self.assertEqual(fracs["C"], 0.0)
        self.assertEqual(fracs["<built-in method time.sleep>"], 1.0)

    def test_a_cpu_gap_alone_flags_the_run_without_naming_a_function(self):
        profile = synthetic_profile([("work", 1, 1.0)], wall=1.0, cpu=0.1)
        report = analyse(profile)
        self.assertTrue(report.mostly_waiting)
        self.assertEqual(report.wait_share, 0.0)
        self.assertEqual(report.reasons, ("CPU time is far below wall time",))

    def test_a_busy_run_with_matching_clocks_is_not_flagged(self):
        profile = synthetic_profile([("work", 1, 1.0)], wall=1.0, cpu=0.98)
        self.assertFalse(analyse(profile).mostly_waiting)


if __name__ == "__main__":
    unittest.main()
