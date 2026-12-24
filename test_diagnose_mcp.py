import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import audit_debug
import codex_ab_test as ab
import diagnose_mcp as diag
import server


class Diagnostics(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()/"sample project"
        self.root.mkdir()
        (self.root/"sample.md").write_text("PRIVATE source", encoding="utf-8")
        self.trace = self.root.parent/"calls.jsonl"

    def test_stdio_missing_executable(self):
        for args in (["init", "-q"], ["add", "sample.md"]):
            subprocess.run(["git", "-C", str(self.root), *args], check=True)
        report = {}
        with patch.dict(os.environ, ECO_LLAMA_SERVER=str(self.root/"missing.exe"),
                        ECO_DATA_DIR=str(self.root.parent/"data")):
            with self.assertRaisesRegex(ab.Invalid, "retrieval_fallback"):
                diag.probe(self.root, "PRIVATE question", report)
        self.assertEqual(report["server"]["modes"]["lexical"], 1)
        self.assertTrue(report["initialized"] and report["context_only"])
        self.assertEqual(report["progress"]["last_stage"], "shutdown")
        self.assertIn("llama_server_missing", json.dumps(report))
        self.assertNotIn("PRIVATE", json.dumps(report))
        self.assertNotIn("sample.md", json.dumps(report))

    def test_successful_stdio_with_fake_inference(self):
        # Exercise the actual stdio protocol without running an LLM.
        script = self.root.parent/"fake.py"
        script.write_text("""
import runpy, sys
from pathlib import Path
sys.path.insert(0, sys.argv.pop(1))
import semantic, reranker
semantic.rank = lambda root, docs, query, engine, stats: [(0,0,d[0],d[1],d[2]) for d in docs]
reranker.RANKER.order = lambda ranked, docs, query: ranked
runpy.run_path(str(Path(sys.path[0])/'server.py'), run_name='__main__')
""", encoding="utf-8")
        for args in (["init", "-q"], ["add", "sample.md"]):
            subprocess.run(["git", "-C", str(self.root), *args], check=True)

        def fake(trace, root):
            return [sys.executable, "-B", str(script), str(ab.HERE), "--audit-trace",
                    str(trace)], str(root)

        report = {}
        with patch.object(ab, "mcp_launch", fake), patch.dict(
                os.environ, ECO_DATA_DIR=str(self.root.parent/"data")):
            diag.probe(self.root, "PRIVATE question", report)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["server"]["modes"]["rerank"], 1)
        self.assertNotIn("PRIVATE", json.dumps(report))

    def test_before_completion(self):
        audit_debug.mark(self.trace, "tools/call")
        audit_debug.mark(self.trace, "semantic")
        self.assertFalse(self.trace.exists())
        self.assertEqual(audit_debug.timeline(self.trace)["last_stage"], "semantic")

    def test_trace_write_fails(self):
        self.trace.mkdir()
        with patch.object(server.meter, "record"), self.assertRaises(OSError):
            server.call("eco_context", {}, self.trace)
        last = audit_debug.timeline(self.trace)["steps"][-1]
        self.assertEqual(last["stage"], "trace_write")
        self.assertIn("errno", last["fault"])

    def test_client_failure_classification(self):
        events = [dict(type="item.completed", item=dict(type="mcp_tool_call", server="eco",
                  tool="eco_context", status="failed", error=dict(message="Transport closed PRIVATE"))),
                  dict(type="item.completed", item=dict(type="agent_message", text="answer")),
                  dict(type="turn.completed", usage=dict(input_tokens=2, cached_input_tokens=0,
                                                          output_tokens=1))]
        row, _ = ab.parse("\n".join(map(json.dumps, events)).encode())
        self.assertEqual(row["mcp"]["failures"][0]["category"], "transport_closed")
        self.assertNotIn("PRIVATE", str(row))

    def test_environment_and_errors(self):
        with patch.dict(os.environ, ECO_MODEL_PATH="PRIVATE", PRIVATE_KEY="PRIVATE"):
            self.assertNotIn("PRIVATE_KEY", diag.environment())
            self.assertNotIn("PRIVATE", str(audit_debug.environment()))
        for exc, category in ((TimeoutError("timeout PRIVATE"), "timeout"),
                              (PermissionError(13, "Permission denied PRIVATE"), "permission_denied"),
                              (ValueError("BF16 SHA-256 mismatch PRIVATE"), "checksum_mismatch")):
            info = audit_debug.fault(exc)
            self.assertEqual(info["category"], category)
            self.assertNotIn("PRIVATE", str(info))
