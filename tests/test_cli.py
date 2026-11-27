import contextlib
import io
import os
import tempfile
import unittest

from worth_rewriting import __version__, cli
from worth_rewriting.boundary import BoundaryUnavailable, measure_boundary

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
HOT = os.path.join(FIX, "fx_hot.py")
SLEEPY = os.path.join(FIX, "fx_sleepy.py")
SHAPE = os.path.join(FIX, "fx_shape.py")

SUBCOMMANDS = ("profile", "forecast", "brief", "check", "boundary")


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main(argv)
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class Help(unittest.TestCase):
    def test_help_lists_every_subcommand(self):
        code, out, _ = run(["--help"])
        self.assertEqual(code, 0)
        for name in SUBCOMMANDS:
            self.assertIn(name, out)

    def test_no_command_prints_help_and_exits_two(self):
        code, out, _ = run([])
        self.assertEqual(code, 2)
        self.assertIn("profile", out)

    def test_version(self):
        code, out, _ = run(["--version"])
        self.assertEqual(code, 0)
        self.assertIn(__version__, out)

    def test_every_subcommand_has_its_own_help(self):
        for name in SUBCOMMANDS:
            code, out, _ = run([name, "--help"])
            self.assertEqual(code, 0, name)
            self.assertIn("usage:", out)


class Profile(unittest.TestCase):
    def test_profile_prints_a_ranked_table_with_the_hot_function_first(self):
        code, out, _ = run(["profile", HOT, "--top", "5"])
        self.assertEqual(code, 0)
        self.assertIn("own share", out)
        lines = out.splitlines()
        # The rule under the header is dashes and spaces only; with one-digit ranks it starts "- ".
        rule = next(i for i, l in enumerate(lines) if "-" in l and set(l) <= {"-", " "})
        first = lines[rule + 1]
        self.assertIn("hot", first)

    def test_profile_accepts_module_function_with_arguments_and_path(self):
        code, out, _ = run(["profile", "fx_count:repeat", "40", "--path", FIX])
        self.assertEqual(code, 0)
        self.assertIn("tiny", out)

    def test_a_target_that_does_not_exist_exits_two(self):
        code, _, err = run(["profile", os.path.join(FIX, "does_not_exist.py")])
        self.assertEqual(code, 2)
        self.assertIn("error", err)


class Forecast(unittest.TestCase):
    def test_forecast_states_the_ceiling_first_then_a_verdict_beside_the_top_function(self):
        code, out, _ = run(["forecast", HOT, "--boundary-ns", "100"])
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("Ceiling first: if hot took zero time"))
        row = next(l for l in out.splitlines() if l.startswith("hot "))
        self.assertIn("worth it", row)
        self.assertIn("Boundary cost per call set by hand: 100.0 ns.", out)
        self.assertIn("Waiting:", out)

    def test_forecast_on_a_sleepy_program_says_waiting(self):
        code, out, _ = run(["forecast", SLEEPY, "--boundary-ns", "100"])
        self.assertEqual(code, 0)
        self.assertIn("waiting on I/O", out)
        self.assertIn("This run is mostly waiting.", out)

    def test_options_change_the_report(self):
        _, loose, _ = run(["forecast", HOT, "--boundary-ns", "100", "--speedup", "2"])
        _, strict, _ = run(["forecast", HOT, "--boundary-ns", "100", "--threshold", "1000"])
        self.assertIn("Assumed kernel speedup 2x.", loose)
        row = next(l for l in strict.splitlines() if l.startswith("hot "))
        self.assertIn("not worth it", row)

    def test_a_negative_boundary_cost_exits_two(self):
        code, _, err = run(["forecast", HOT, "--boundary-ns", "-5"])
        self.assertEqual(code, 2)
        self.assertIn("must not be negative", err)


class Brief(unittest.TestCase):
    def test_brief_writes_the_files_and_prints_what_it_did(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, "b")
            code, out, _ = run(["brief", SHAPE, "--out-dir", out_dir, "--boundary-ns", "100"])
            self.assertEqual(code, 0)
            for name in ("REWRITE_BRIEF.md", "visible_inputs.json", "heldout_inputs.json"):
                self.assertTrue(os.path.isfile(os.path.join(out_dir, name)), name)
            self.assertIn("Function: score", out)
            self.assertIn("Sampled 12 calls: 9 shown, 3 held out.", out)

    def test_brief_can_name_a_function(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, _ = run(["brief", SHAPE, "--function", "run", "--out-dir", tmp, "--boundary-ns", "100"])
            self.assertEqual(code, 0)
            self.assertIn("Function: run", out)

    def test_brief_rejects_an_unknown_function(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, _, err = run(["brief", SHAPE, "--function", "nope", "--out-dir", tmp, "--boundary-ns", "100"])
            self.assertEqual(code, 2)
            self.assertIn("nope", err)


class Boundary(unittest.TestCase):
    def test_boundary_prints_the_cost_or_says_why_not(self):
        try:
            measure_boundary(calls=500, repeats=1)
            available = True
        except BoundaryUnavailable:
            available = False
        code, out, err = run(["boundary", "--calls", "3000", "--repeats", "3"])
        if available:
            self.assertEqual(code, 0)
            self.assertIn("One call across the boundary costs", out)
            self.assertIn(" ns ", out)
        else:
            self.assertEqual(code, 2)
            self.assertIn("boundary:", err)


if __name__ == "__main__":
    unittest.main()
