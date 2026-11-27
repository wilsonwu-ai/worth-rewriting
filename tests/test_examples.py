"""The README quickstart, run for real on the files in examples/."""
import contextlib
import io
import os
import tempfile
import unittest

from worth_rewriting import cli

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXAMPLES = os.path.join(ROOT, "examples")
HOT_SCRIPT = os.path.join(EXAMPLES, "hot_script.py")
PAIRS_PROGRAM = os.path.join(EXAMPLES, "pairs_program.py")


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv)
    return code, out.getvalue(), err.getvalue()


class Examples(unittest.TestCase):
    def test_forecast_on_the_example_script_puts_a_verdict_next_to_its_top_function(self):
        code, out, _ = run(["forecast", HOT_SCRIPT, "--boundary-ns", "100"])
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("Ceiling first: if count_duplicates took zero time"))
        row = next(l for l in out.splitlines() if l.startswith("count_duplicates "))
        self.assertIn("worth it", row)

    def test_brief_then_check_works_end_to_end_on_the_pairs_example(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, "brief")
            code, out, _ = run(["brief", PAIRS_PROGRAM, "--out-dir", out_dir, "--boundary-ns", "100"])
            self.assertEqual(code, 0)
            self.assertIn("Function: count_pairs", out)
            code, out, err = run([
                "check", "pairs_slow:count_pairs", "pairs_fast:count_pairs",
                "--inputs", os.path.join(out_dir, "visible_inputs.json"),
                os.path.join(out_dir, "heldout_inputs.json"),
                "--program", PAIRS_PROGRAM, "--path", EXAMPLES, "--rounds", "3"])
            self.assertEqual(code, 0, out + err)
            self.assertIn("Equivalence: EQUIVALENT", out)
            self.assertIn("Forecast from share", out)
            self.assertIn("Measured whole-program gain", out)


if __name__ == "__main__":
    unittest.main()
