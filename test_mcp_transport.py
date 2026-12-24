"""Offline end-to-end MCP stdio and SQLite regression tests."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest


class MCPTransport(unittest.TestCase):
    def test_stdio_and_persistent_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            root.mkdir()
            (root / "example.py").write_text("def count_items(items):\n    return len(items)\n", encoding="utf-8")
            data = Path(tmp) / "data"
            env = dict(os.environ, ECO_DATA_DIR=str(data), ECO_TELEMETRY="1")
            args = dict(root=str(root), query="count_items", max_chars=4000)
            messages = [
                ("initialize", {"protocolVersion": "2024-11-05"}),
                ("tools/list", {}),
                ("tools/call", {"name": "eco_context", "arguments": args}),
                ("tools/call", {"name": "eco_context", "arguments": args}),
                ("tools/call", {"name": "eco_stats", "arguments": {}}),
                ("tools/call", {"name": "eco_history", "arguments": {"limit": 2}}),
                ("tools/call", {"name": "eco_benchmark", "arguments": {"baseline": 1, "candidate": 2}}),
                ("tools/call", {"name": "eco_model_control", "arguments": {"action": "stop"}}),
            ]
            payload = "\n".join(json.dumps(dict(jsonrpc="2.0", id=i, method=m, params=p))
                                for i, (m, p) in enumerate(messages)) + "\n"
            proc = subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("server.py"))],
                                  input=payload, text=True, encoding="utf-8", capture_output=True,
                                  env=env, timeout=30, check=True)
            replies = [json.loads(line) for line in proc.stdout.splitlines()]
            self.assertEqual([r["id"] for r in replies], list(range(len(messages))))
            self.assertTrue(all(r["jsonrpc"] == "2.0" and "result" in r for r in replies))
            results = [r["result"] for r in replies]
            self.assertEqual(results[0]["serverInfo"]["name"], "codex-eco")
            self.assertEqual({t["name"] for t in results[1]["tools"]},
                             {"eco_context", "eco_stats", "eco_history", "eco_benchmark",
                              "eco_model_status", "eco_model_control"})
            for result in results[2:]:
                self.assertFalse(result["isError"], result)
            first, second = [r["content"][0]["text"] for r in results[2:4]]
            self.assertEqual(first, second)
            self.assertIn("return len(items)", first)
            stats, history, comparison, stop = [
                json.loads(r["content"][0]["text"]) for r in results[4:]]
            self.assertEqual(stats["calls"], 2)
            self.assertEqual(stats["unsaved"], 0)
            self.assertGreater(stats["repeated"], 0)
            self.assertEqual([r["id"] for r in history], [2, 1])
            self.assertEqual(comparison["delta"]["chars"], 0)
            self.assertEqual(stop, {"running": False, "reranker_running": False})
            with closing(sqlite3.connect(data / "telemetry.sqlite3")) as db:
                rows = db.execute("SELECT failed, chars, repeated FROM calls ORDER BY id").fetchall()
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0], (0, len(first), 0))
            self.assertEqual(rows[1][:2], (0, len(second)))
            self.assertGreater(rows[1][2], 0)


if __name__ == "__main__":
    unittest.main()
