import contextlib
import io
import platform
import random
import unittest

from bench import run_bench, workloads


def brute_force_pairs(items, target):
    """Count pairs the long way, independent of both implementations."""
    return sum(1 for i in range(len(items)) for j in range(i + 1, len(items)) if items[i] + items[j] == target)


class Workloads(unittest.TestCase):
    def test_the_slow_and_the_fast_pair_counters_agree_with_brute_force(self):
        for seed in range(8):
            rng = random.Random(seed)
            items = [rng.randrange(0, 12) for _ in range(rng.randrange(0, 40))]
            target = rng.randrange(0, 24)
            expected = brute_force_pairs(items, target)
            self.assertEqual(workloads.count_pairs(items, target), expected)
            self.assertEqual(workloads.count_pairs_fast(items, target), expected)

    def test_the_pair_counters_agree_on_edge_values(self):
        for items, target in (([], 0), ([5], 5), ([5, 5], 10), ([-1, 1, 0, 0], 0)):
            self.assertEqual(workloads.count_pairs(items, target), workloads.count_pairs_fast(items, target))

    def test_every_workload_is_deterministic_for_a_seed(self):
        for _, fn, _ in workloads.WORKLOADS:
            size = workloads.SIZES[fn][1] // 4 or 1
            func = getattr(workloads, fn)
            self.assertEqual(func(3, size), func(3, size), fn)

    def test_the_seed_changes_the_data(self):
        self.assertNotEqual(workloads.chatty(1, 500), workloads.chatty(2, 500))
        self.assertNotEqual(workloads.hot_spot(1, 300), workloads.hot_spot(2, 300))

    def test_there_are_four_workloads_and_sizes_for_each(self):
        names = [fn for _, fn, _ in workloads.WORKLOADS]
        self.assertEqual(names, ["hot_spot", "flat", "waiting", "chatty"])
        for name in names:
            full, quick = workloads.SIZES[name]
            self.assertGreater(full, quick)


class QuickBench(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cls.code = run_bench.main(["--quick"])
        cls.out = buf.getvalue()

    def test_it_exits_zero_and_prints_a_table_of_the_four_workloads(self):
        self.assertEqual(self.code, 0)
        lines = self.out.splitlines()
        self.assertTrue(lines[0].startswith("| workload |"))
        for label, _, _ in workloads.WORKLOADS:
            self.assertTrue(any(l.startswith(f"| {label} |") for l in lines), label)

    def test_the_last_line_names_the_command_and_the_machine(self):
        last = self.out.strip().splitlines()[-1]
        self.assertEqual(
            last, f"Measured with python3 bench/run_bench.py, Python {platform.python_version()}, {platform.machine()}.")

    def test_the_fix_table_and_the_sentences_are_present(self):
        self.assertIn("| old function share |", self.out)
        self.assertIn("In the hot spot workload", self.out)
        self.assertIn("measured whole-program gain", self.out)

    def test_nothing_but_markdown_is_printed(self):
        for line in self.out.splitlines():
            self.assertTrue(line == "" or line.startswith("|") or line[0].isalpha(), line)
        self.assertNotIn("Traceback", self.out)


if __name__ == "__main__":
    unittest.main()
