import json
import unittest
from codex_usage import summarize


def capture(*events):
    return [json.dumps(e) for e in events]


def completed(**changes):
    usage = dict(input_tokens=100, cached_input_tokens=40, output_tokens=20,
                 reasoning_output_tokens=8, cache_write_input_tokens=5)
    usage.update(changes)
    return dict(type="turn.completed", usage=usage)


class CodexUsage(unittest.TestCase):
    def test_counts_and_privacy(self):
        report = summarize(capture({"type": "item.completed", "text": "PRIVATE"}, completed()))
        self.assertEqual(report["usage"]["total_tokens"], 120)
        self.assertEqual(report["usage"]["uncached_input_tokens"], 60)
        self.assertEqual(report["usage"]["reasoning_output_tokens"], 8)
        self.assertNotIn("PRIVATE", json.dumps(report))
        self.assertFalse(report["task_success_verified"])

    def test_older_schema(self):
        event = completed()
        del event["usage"]["reasoning_output_tokens"]
        del event["usage"]["cache_write_input_tokens"]
        self.assertIsNone(summarize(capture(event))["usage"]["reasoning_output_tokens"])

    def test_invalid_counters(self):
        for changes in ({"input_tokens": True}, {"output_tokens": -1},
                        {"cached_input_tokens": 101}, {"reasoning_output_tokens": 21}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                summarize(capture(completed(**changes)))

    def test_incomplete_or_duplicate(self):
        for events in ([], [completed(), completed()],
                       [{"type": "turn.failed"}, completed()]):
            with self.subTest(events=events), self.assertRaises(ValueError):
                summarize(capture(*events))

    def test_malformed(self):
        for lines in (["{"], ["[]"], ['{"type":"turn.completed"}']):
            with self.assertRaises(ValueError):
                summarize(lines)
