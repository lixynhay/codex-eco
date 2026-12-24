import unittest
from compare_usage import compare


def record(tokens=100, passed=True, task="a"):
    return dict(task_id=task, fixture_sha256="fixture", model="model",
                reasoning_effort="medium", codex_version="test",
                cache_policy="fresh", repeat=1, passed=passed,
                usage=dict(input_tokens=tokens, cached_input_tokens=0,
                           uncached_input_tokens=tokens, output_tokens=20,
                           total_tokens=tokens+20, reasoning_output_tokens=None))


class CompareUsage(unittest.TestCase):
    def test_savings(self):
        result = compare([record()], [record(70)])
        self.assertEqual(result["matched_success_savings_pct"], 25)
        self.assertTrue(result["quality_gate_passed"])

    def test_regression(self):
        result = compare([record(), record(task="b")],
                         [record(50, False), record(70, task="b")])
        self.assertFalse(result["quality_gate_passed"])
        self.assertEqual(result["regressions"], 1)
        self.assertEqual(result["both_passed"], 1)
        self.assertEqual(result["all_tokens"]["candidate"]["total_tokens"], 160)

    def test_mismatch_and_duplicate(self):
        for a, b in (([record()], [record(task="b")]),
                     ([record(), record()], [record()]), ([], [])):
            with self.assertRaises(ValueError):
                compare(a, b)

    def test_no_success(self):
        result = compare([record(passed=False)], [record(passed=False)])
        self.assertFalse(result["quality_gate_passed"])
        self.assertIsNone(result["matched_success_savings_pct"])

    def test_reasoning_bounds(self):
        for count in (0, 20, None, 21):
            with self.subTest(count=count):
                row = record()
                row["usage"]["reasoning_output_tokens"] = count
                if count == 21:
                    with self.assertRaises(ValueError):
                        compare([record()], [row])
                else:
                    self.assertTrue(compare([record()], [row])["quality_gate_passed"])
