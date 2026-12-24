import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import codex_ab_test as ab


def stream(eco=False, header="Eco 1 mode=git search=rerank snippets=2 errors=0"):
    items = [dict(type="command_execution", command="PRIVATE")]
    if eco:
        items.append(dict(type="mcp_tool_call", server="eco", tool="eco_context",
                          status="completed", result={"content": [
                              {"type": "text", "text": header + "\nPRIVATE"}]}))
    items.append(dict(type="agent_message", text="PRIVATE answer"))
    events = [dict(type="item.completed", item=i) for i in items]
    events.append(dict(type="turn.completed", usage=dict(
        input_tokens=50 if eco else 100, cached_input_tokens=20, output_tokens=10,
        reasoning_output_tokens=3)))
    return ("\n".join(map(json.dumps, events))+"\n").encode()


class Audit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root = base / "demo"
        self.root.mkdir()
        prompt = base / "prompt.txt"
        prompt.write_text("PRIVATE пример", encoding="utf-8-sig")
        self.args = argparse.Namespace(root=self.root, prompt_file=prompt, model="demo",
            effort="medium", timeout=60, answers_dir=base/"answers", run=True, eco_first=False)
        self.calls = []
        self.report = {}
        for mock in (patch.object(ab, "snapshot", return_value=b"stable"),
                     patch.object(ab, "check_models"),
                     patch.object(ab.shutil, "which", return_value="codex"),
                     patch.object(ab.subprocess, "run", side_effect=self.fake)):
            mock.start()
            self.addCleanup(mock.stop)

    def fake(self, cmd, **kwargs):
        if "--help" in cmd:
            data = b"--json --ephemeral --ignore-user-config --sandbox"
        elif "--version" in cmd:
            data = b"codex-cli 1.0"
        else:
            self.calls.append((cmd, kwargs))
            data = stream(any("mcp_servers.eco.command" in x for x in cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout=data)

    def test_pair(self):
        ab.run(self.args, self.report)
        (a, first), (b, second) = self.calls
        self.assertEqual(first["input"], second["input"])
        self.assertIn("PRIVATE пример", first["input"].decode())
        for cmd in (a, b):
            self.assertNotIn("PRIVATE", str(cmd))
            self.assertEqual(cmd[cmd.index("--sandbox")+1], "read-only")
            self.assertIn("--ignore-user-config", cmd)
            self.assertEqual(cmd[-1], "-")
        self.assertNotIn("mcp_servers", str(a))
        self.assertIn("eco_context", str(b))
        self.assertEqual(self.report["comparison"]["total_tokens"]["saved"], 50)
        self.assertEqual(self.report["eco"]["rerank_calls"], 1)
        self.assertEqual(self.report["eco"]["tool_calls"], 2)
        self.assertNotIn("PRIVATE", json.dumps(self.report))
        self.assertEqual((self.args.answers_dir/"eco.md").read_text(), "PRIVATE answer")

    def test_dry(self):
        self.args.run = False
        ab.run(self.args, self.report)
        self.assertFalse(self.calls)
        self.assertFalse(self.args.answers_dir.exists())

    def test_wrong_arm(self):
        for arm, raw in [("eco", stream()), ("baseline", stream(True)),
                         ("eco", stream(True, "Eco 1 search=semantic fallback=rank_error")),
                         ("eco", stream(True, "Eco 1 search=rerank snippets=0 errors=0"))]:
            self.assertTrue(ab.issues(arm, ab.parse(raw)[0]))

    def test_reject_incomplete(self):
        for raw in (stream()+stream(), b'{"type":"turn.failed"}', b'{}'):
            with self.assertRaises(ValueError):
                ab.parse(raw)

    def test_changed_checkout(self):
        with patch.object(ab, "snapshot", side_effect=[b"a", b"a", b"b"]):
            with self.assertRaises(ab.Invalid):
                ab.run(self.args, self.report)
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn("comparison", self.report)

    def test_answer_path(self):
        self.args.answers_dir = self.root / "private"
        with self.assertRaises(ab.Invalid):
            ab.run(self.args, self.report)
        self.assertFalse(self.calls)

    def test_no_retry_after_failure(self):
        self.args.eco_first = True
        with patch.object(ab, "parse", return_value=ab.parse(stream())):
            with self.assertRaises(ab.Invalid):
                ab.run(self.args, self.report)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.report["stage"], "eco")
        self.assertNotIn("comparison", self.report)

    def test_local_config(self):
        (self.root/".codex").mkdir()
        (self.root/".codex/config.toml").touch()
        with self.assertRaises(ab.Invalid):
            ab.run(self.args, self.report)
        self.assertFalse(self.calls)
