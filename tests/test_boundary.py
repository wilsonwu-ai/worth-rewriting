import statistics
import unittest

from worth_rewriting.boundary import BoundaryUnavailable, measure_boundary, resolve


def _measure(**kw):
    try:
        return measure_boundary(**kw)
    except BoundaryUnavailable as exc:
        raise unittest.SkipTest(f"ctypes could not find libc here: {exc}")


class BoundaryMeasurement(unittest.TestCase):
    def test_the_cost_of_one_foreign_call_is_a_positive_number(self):
        cost = _measure(calls=3000, repeats=3)
        self.assertGreater(cost.seconds, 0.0)
        self.assertGreater(cost.ctypes_seconds, 0.0)
        self.assertGreater(cost.python_seconds, 0.0)

    def test_the_answer_is_the_median_of_the_repeats(self):
        cost = _measure(calls=2000, repeats=5)
        self.assertEqual(len(cost.samples), 5)
        median = statistics.median(cost.samples)
        if median > 0:
            self.assertEqual(cost.seconds, median)
        else:
            self.assertEqual(cost.seconds, cost.ctypes_seconds)

    def test_a_foreign_call_costs_more_than_a_plain_call_in_a_longer_run(self):
        cost = _measure(calls=20000, repeats=5)
        self.assertGreater(cost.ctypes_seconds, cost.python_seconds)

    def test_bad_counts_are_rejected(self):
        with self.assertRaises(ValueError):
            measure_boundary(calls=0)
        with self.assertRaises(ValueError):
            measure_boundary(repeats=0)


class Resolve(unittest.TestCase):
    def test_a_hand_set_cost_is_used_as_given(self):
        seconds, note = resolve(250.0)
        self.assertAlmostEqual(seconds, 250.0e-9)
        self.assertIn("250.0 ns", note)

    def test_a_negative_cost_is_rejected(self):
        with self.assertRaises(ValueError):
            resolve(-1.0)

    def test_without_an_override_the_cost_is_measured(self):
        _measure(calls=1000, repeats=2)  # skips the test when libc is unavailable
        seconds, note = resolve(None, calls=1000, repeats=2)
        self.assertGreater(seconds, 0.0)
        self.assertIn("measured", note)


if __name__ == "__main__":
    unittest.main()
