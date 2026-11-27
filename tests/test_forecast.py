import math
import os
import tempfile
import unittest

from worth_rewriting.forecast import (
    NOT_WORTH_IT, WAITING_ON_IO, WORTH_IT, adjusted_gain, amdahl_ceiling, amdahl_gain,
    forecast_function, forecast_profile, required_speedup)
from worth_rewriting.profiler import run_profile, synthetic_profile
from worth_rewriting.report import format_forecast


class AmdahlMath(unittest.TestCase):
    def test_twenty_percent_gives_ceiling_of_one_and_a_quarter(self):
        self.assertAlmostEqual(amdahl_ceiling(0.2), 1.25)

    def test_ceiling_is_unbounded_when_everything_is_covered(self):
        self.assertTrue(math.isinf(amdahl_ceiling(1.0)))

    def test_gain_matches_an_independent_form_of_the_formula(self):
        for p in (0.1, 0.2, 0.5, 0.9, 0.99):
            for s in (1.0, 2.0, 10.0, 37.5):
                expected = s / (s * (1.0 - p) + p)  # same law, algebraically rearranged
                self.assertAlmostEqual(amdahl_gain(p, s), expected, places=9)

    def test_gain_at_kernel_speedup_one_is_one(self):
        for p in (0.0, 0.3, 0.8):
            self.assertAlmostEqual(amdahl_gain(p, 1.0), 1.0)

    def test_gain_stays_below_ceiling_and_approaches_it(self):
        p = 0.6
        self.assertLess(amdahl_gain(p, 10.0), amdahl_ceiling(p))
        self.assertAlmostEqual(amdahl_gain(p, 1e9) / amdahl_ceiling(p), 1.0, places=6)

    def test_bad_arguments_are_rejected(self):
        with self.assertRaises(ValueError):
            amdahl_ceiling(1.5)
        with self.assertRaises(ValueError):
            amdahl_gain(0.5, 0.0)
        with self.assertRaises(ValueError):
            adjusted_gain(-0.1, 2.0, 1, 0.0, 1.0)


class BoundaryTerm(unittest.TestCase):
    def test_boundary_cost_lowers_the_forecast(self):
        plain = amdahl_gain(0.8, 10.0)
        adjusted = adjusted_gain(0.8, 10.0, 1000, 1e-6, 1.0)
        self.assertLess(adjusted, plain)
        self.assertAlmostEqual(adjusted, 1.0 / (0.2 + 0.08 + 1000 * 1e-6 / 1.0), places=9)

    def test_boundary_cost_can_push_the_forecast_below_one(self):
        adjusted = adjusted_gain(0.8, 10.0, 1_000_000, 1e-6, 1.0)
        self.assertLess(adjusted, 1.0)
        self.assertAlmostEqual(adjusted, 1.0 / (0.2 + 0.08 + 1.0), places=9)

    def test_no_crossings_means_no_change(self):
        self.assertAlmostEqual(adjusted_gain(0.4, 5.0, 0, 3e-6, 2.0), amdahl_gain(0.4, 5.0))

    def test_required_speedup_round_trips(self):
        p, target, crossings, cost, total = 0.7, 1.2, 1000, 2e-6, 1.0
        s = required_speedup(p, target, crossings, cost, total)
        self.assertIsNotNone(s)
        self.assertAlmostEqual(adjusted_gain(p, s, crossings, cost, total), target, places=9)

    def test_required_speedup_is_none_when_the_ceiling_is_too_low(self):
        self.assertIsNone(required_speedup(0.1, 2.0))

    def test_required_speedup_is_none_when_boundary_cost_uses_up_the_room(self):
        self.assertIsNone(required_speedup(0.7, 1.2, crossings=1_000_000, boundary_seconds=1e-6, total_seconds=1.0))


class Verdicts(unittest.TestCase):
    def test_flat_profile_of_ten_functions_is_not_worth_it_at_10x(self):
        profile = synthetic_profile([(f"f{i}", 1, 0.1) for i in range(10)])
        rows = forecast_profile(profile, speedup=10.0)
        self.assertEqual(len(rows), 10)
        for row in rows:
            self.assertEqual(row.verdict, NOT_WORTH_IT)
            self.assertAlmostEqual(row.gain, 1.0 / (0.9 + 0.1 / 10.0), places=6)

    def test_single_hot_function_is_worth_it(self):
        profile = synthetic_profile([("hot", 1, 0.9), ("rest", 5, 0.1)])
        top = forecast_profile(profile, speedup=10.0)[0]
        self.assertEqual(top.name, "hot")
        self.assertEqual(top.verdict, WORTH_IT)
        self.assertAlmostEqual(top.gain, 1.0 / (0.1 + 0.09), places=6)
        self.assertAlmostEqual(top.ceiling, 10.0, places=6)

    def test_threshold_is_configurable(self):
        profile = synthetic_profile([("a", 1, 0.5), ("b", 1, 0.5)])
        loose = forecast_function(profile, profile.find("a"), 10.0, 0.0, threshold=1.5)
        strict = forecast_function(profile, profile.find("a"), 10.0, 0.0, threshold=2.0)
        self.assertEqual(loose.verdict, WORTH_IT)   # forecast is 1 / 0.55
        self.assertEqual(strict.verdict, NOT_WORTH_IT)

    def _chatty(self):
        return synthetic_profile([
            ("step", 1_000_000, 0.6, 0.6, [("driver", 1_000_000)]),
            ("driver", 1, 0.3, 0.9, [("main", 1)]),
            ("main", 1, 0.1, 1.0),
        ])

    def test_boundary_cost_flips_a_chatty_hot_spot_to_not_worth_it(self):
        profile = self._chatty()
        free = forecast_function(profile, profile.find("step"), 10.0, 0.0)
        costly = forecast_function(profile, profile.find("step"), 10.0, 5e-7)
        self.assertEqual(free.verdict, WORTH_IT)
        self.assertEqual(costly.verdict, NOT_WORTH_IT)
        self.assertAlmostEqual(costly.gain, 1.0 / (0.4 + 0.06 + 1_000_000 * 5e-7 / 1.0), places=9)
        self.assertIn("crossings", costly.reason)

    def test_next_candidate_is_the_caller_when_boundary_cost_sinks_the_function(self):
        profile = self._chatty()
        costly = forecast_function(profile, profile.find("step"), 10.0, 5e-7)
        self.assertEqual(costly.next_candidate, "driver")
        self.assertGreater(costly.next_gain, costly.gain)
        self.assertAlmostEqual(costly.next_gain, 1.0 / (0.1 + 0.09 + 1 * 5e-7 / 1.0), places=4)
        free = forecast_function(profile, profile.find("step"), 10.0, 0.0)
        self.assertIsNone(free.next_candidate)

    def test_blocking_calls_and_their_callers_get_the_waiting_verdict(self):
        profile = synthetic_profile([
            ("<built-in method time.sleep>", 20, 0.8, 0.8, [("wait_for_reply", 20)]),
            ("wait_for_reply", 20, 0.01, 0.81, [("main", 1)]),
            ("crunch", 5, 0.19, 0.19, [("main", 1)]),
            ("main", 1, 0.0, 1.0),
        ])
        rows = {r.name: r for r in forecast_profile(profile, speedup=10.0)}
        self.assertEqual(rows["<built-in method time.sleep>"].verdict, WAITING_ON_IO)
        self.assertEqual(rows["wait_for_reply"].verdict, WAITING_ON_IO)
        self.assertNotEqual(rows["crunch"].verdict, WAITING_ON_IO)

    def test_library_code_is_hidden_unless_asked_for(self):
        profile = synthetic_profile([("<built-in method builtins.sum>", 3, 0.5), ("mine", 1, 0.5)])
        self.assertEqual([r.name for r in forecast_profile(profile)], ["mine"])
        everything = {r.name: r for r in forecast_profile(profile, include_all=True)}
        self.assertEqual(everything["<built-in method builtins.sum>"].verdict, NOT_WORTH_IT)
        self.assertIn("library", everything["<built-in method builtins.sum>"].reason)

    def test_total_basis_uses_time_including_callees(self):
        profile = self._chatty()
        stat = profile.find("driver")
        own = forecast_function(profile, stat, 10.0, 0.0, basis="own")
        total = forecast_function(profile, stat, 10.0, 0.0, basis="total")
        self.assertAlmostEqual(own.share, stat.own_share)
        self.assertAlmostEqual(total.share, stat.total_share)
        self.assertGreater(total.gain, own.gain)

    def test_unknown_basis_is_rejected(self):
        profile = self._chatty()
        with self.assertRaises(ValueError):
            forecast_function(profile, profile.find("step"), basis="median")

    def test_report_states_the_ceiling_first_and_keeps_every_reason(self):
        profile = synthetic_profile([("hot", 1, 0.9), ("rest", 5, 0.1)])
        rows = forecast_profile(profile, speedup=10.0)
        text = format_forecast(rows, 10.0, 1.2, "own")
        self.assertTrue(text.startswith("Ceiling first: if hot took zero time"))
        self.assertIn("- rest:", text)
        self.assertIn("- hot:", text)


class RealFlatProfile(unittest.TestCase):
    def test_ten_generated_functions_near_ten_percent_each_are_not_worth_it(self):
        funcs = "".join(
            f"def f{k}(n):\n    t = 0\n    for i in range(n):\n        t += (i * 3 + {k}) % 7\n    return t\n\n"
            for k in range(10))
        main = "def main():\n    return sum(f(120000) for f in (" + ", ".join(f"f{k}" for k in range(10)) + "))\n\n"
        src = funcs + main + 'if __name__ == "__main__":\n    main()\n'
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "fx_flat_generated.py")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(src)
            profile = run_profile(path)
        rows = [r for r in forecast_profile(profile, speedup=10.0) if r.name.startswith("f")]
        self.assertEqual(len(rows), 10)
        self.assertLess(max(r.share for r in rows), 0.185)  # below this share, 10x gives under 1.2x
        for row in rows:
            self.assertEqual(row.verdict, NOT_WORTH_IT)


if __name__ == "__main__":
    unittest.main()
