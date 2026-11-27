import json
import os
import re
import tempfile
import unittest

from worth_rewriting.brief import (
    SampledCall, ArgShape, _json_safe, choose_function, describe_arg, make_brief, sample_calls,
    split_holdout, summarise_shapes)
from worth_rewriting.profiler import run_profile
from worth_rewriting.render import fmt_x

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
HOT = os.path.join(FIX, "fx_hot.py")
SHAPE = os.path.join(FIX, "fx_shape.py")
BONUSES = [900000 + k * 1001 for k in range(12)]   # what fx_shape passes as its second argument


class BriefForHotSpot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = make_brief(HOT, boundary_seconds=1e-7)

    def test_the_brief_names_the_hot_function_and_its_caller(self):
        self.assertEqual(self.result.stat.name, "hot")
        caller = self.result.stat.callers[0]
        self.assertTrue(caller.key.endswith("(main)"))
        self.assertIn("# Rewrite brief: `hot`", self.result.text)
        self.assertIn(f"`{caller.key}`", self.result.text)

    def test_the_forecast_on_screen_is_the_one_that_was_computed(self):
        fc = self.result.forecast
        self.assertIn(f"Verdict: **{fc.verdict}**", self.result.text)
        self.assertIn(f"{fmt_x(fc.ceiling)} faster", self.result.text)
        self.assertIn(fmt_x(fc.gain), self.result.text)

    def test_the_procedure_is_numbered_one_to_seven(self):
        steps = re.findall(r"^(\d)\. ", self.result.text, flags=re.MULTILINE)
        self.assertEqual(steps, [str(n) for n in range(1, 8)])

    def test_the_gate_and_the_equivalence_command_are_spelled_out(self):
        text = self.result.text
        self.assertIn("worth-rewriting check fx_hot:hot fx_hot_new:hot", text)
        self.assertIn("EQUIVALENT", text)
        self.assertIn("faster per call", text)

    def test_a_single_call_is_recorded_with_its_argument(self):
        self.assertEqual(self.result.sampled, 1)
        self.assertEqual(self.result.visible, [[1500]])
        self.assertEqual(self.result.heldout, [])


class SamplingAndHoldout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = make_brief(SHAPE, boundary_seconds=1e-7)

    def test_every_fourth_call_is_held_out(self):
        self.assertEqual(self.result.sampled, 12)
        self.assertEqual(len(self.result.visible), 9)
        self.assertEqual([v[1] for v in self.result.heldout], [BONUSES[i] for i in (3, 7, 11)])

    def test_held_out_values_do_not_appear_in_the_brief(self):
        for i in (3, 7, 11):
            self.assertNotIn(str(BONUSES[i]), self.result.text)
        self.assertIn(str(BONUSES[0]), self.result.text)   # shown examples do appear

    def test_argument_shapes_are_summarised_from_the_shown_calls(self):
        self.assertIn("| `values` | list | 20 to 20 |", self.result.text)
        self.assertIn("| `bonus` | int |", self.result.text)
        self.assertIn(f"{BONUSES[0]} to {BONUSES[10]}", self.result.text)   # call 11 is held out

    def test_the_sample_limit_is_respected(self):
        limited = make_brief(SHAPE, boundary_seconds=1e-7, sample_limit=5)
        self.assertEqual(limited.sampled, 5)
        recorded = [c for c in limited.visible] + limited.heldout
        self.assertEqual(len(recorded), 5)

    def test_files_are_written_and_hold_what_the_result_says(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, "brief")
            result = make_brief(SHAPE, boundary_seconds=1e-7, out_dir=out_dir)
            self.assertEqual(sorted(result.files),
                             ["REWRITE_BRIEF.md", "heldout_inputs.json", "visible_inputs.json"])
            with open(os.path.join(out_dir, "visible_inputs.json"), encoding="utf-8") as fh:
                self.assertEqual(json.load(fh), result.visible)
            with open(os.path.join(out_dir, "heldout_inputs.json"), encoding="utf-8") as fh:
                self.assertEqual(json.load(fh), result.heldout)
            with open(os.path.join(out_dir, "REWRITE_BRIEF.md"), encoding="utf-8") as fh:
                self.assertEqual(fh.read(), result.text)

    def test_recorded_inputs_are_the_same_on_every_run(self):
        again = make_brief(SHAPE, boundary_seconds=1e-7)
        self.assertEqual(json.dumps(again.visible), json.dumps(self.result.visible))
        self.assertEqual(json.dumps(again.heldout), json.dumps(self.result.heldout))


class Pieces(unittest.TestCase):
    def test_split_holdout_takes_every_nth_item(self):
        visible, held = split_holdout(list(range(8)), every=4)
        self.assertEqual(held, [3, 7])
        self.assertEqual(visible, [0, 1, 2, 4, 5, 6])

    def test_a_short_list_still_holds_one_back_but_a_single_item_does_not(self):
        self.assertEqual(split_holdout([10, 11, 12], every=4), ([10, 11], [12]))
        self.assertEqual(split_holdout([10], every=4), ([10], []))
        self.assertEqual(split_holdout([], every=4), ([], []))

    def test_every_must_be_at_least_two(self):
        with self.assertRaises(ValueError):
            split_holdout([1, 2, 3], every=1)

    def test_describe_arg_reports_type_size_and_plain_numbers_only(self):
        self.assertEqual(describe_arg("xs", [1, 2, 3]), ArgShape("xs", "list", 3, None))
        self.assertEqual(describe_arg("n", 7), ArgShape("n", "int", None, 7.0))
        self.assertIsNone(describe_arg("x", float("nan")).number)
        self.assertIsNone(describe_arg("flag", True).number)
        self.assertEqual(describe_arg("s", "abcd").size, 4)

    def test_only_plain_json_values_are_recordable(self):
        self.assertTrue(_json_safe([1, 2.5, "a", None, {"k": [True]}]))
        self.assertFalse(_json_safe((1, 2)))
        self.assertFalse(_json_safe({1: "int key"}))
        self.assertFalse(_json_safe({"a": {1, 2}}))

    def test_summaries_give_ranges_per_argument_position(self):
        calls = [
            SampledCall((ArgShape("a", "int", None, 4.0), ArgShape("b", "list", 2, None)), None),
            SampledCall((ArgShape("a", "float", None, -1.5), ArgShape("b", "list", 9, None)), None),
        ]
        rows = summarise_shapes(calls)
        self.assertEqual([r.name for r in rows], ["a", "b"])
        self.assertEqual(rows[0].types, ("float", "int"))
        self.assertEqual((rows[0].num_min, rows[0].num_max), (-1.5, 4.0))
        self.assertEqual((rows[1].size_min, rows[1].size_max), (2, 9))

    def test_choose_function_picks_your_heaviest_or_the_one_named(self):
        profile = run_profile(HOT)
        self.assertEqual(choose_function(profile).name, "hot")
        self.assertEqual(choose_function(profile, "cold").name, "cold")
        with self.assertRaises(ValueError):
            choose_function(profile, "no_such_function")
        sleepy = run_profile(os.path.join(FIX, "fx_sleepy.py"))
        with self.assertRaises(ValueError):
            choose_function(sleepy, "<built-in method time.sleep>")

    def test_sample_calls_skips_calls_to_other_functions(self):
        profile = run_profile(SHAPE)
        calls = sample_calls(SHAPE, profile.find("run"), limit=10)
        self.assertEqual(len(calls), 1)    # run is called once; score is not recorded for it
        self.assertEqual(calls[0].shapes, ())


if __name__ == "__main__":
    unittest.main()
