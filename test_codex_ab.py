import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import codex_ab_test as ab
import server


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
            effort="medium", timeout=60, answers_dir=base/"answers", run=True, eco_first=False, eco_only=False)
        self.calls = []
        self.report = {}
        for mock in (patch.object(ab, "snapshot", return_value=b"stable"),
                     patch.object(ab, "check_models"),
                     patch.object(ab.shutil, "which", return_value="codex"),
                     patch.object(ab.subprocess, "run", side_effect=self.fake)):
            mock.start()
            self.addCleanup(mock.stop)

    def fake(self, cmd, **kwargs):
        if cmd[1:3] == ["mcp", "get"]:
            self.config_cmd = cmd
            data = json.dumps(dict(enabled=True, enabled_tools=["eco_context"])).encode()
        elif "--audit-trace" in cmd:
            self.catalog_payload = kwargs["input"]
            replies = [dict(id=1, result={}), dict(id=2, result=server.handle(
                {"method": "tools/list"}, self.root/"catalog.jsonl"))]
            data = "\n".join(map(json.dumps, replies)).encode()
        elif "--help" in cmd:
            data = b"--json --ephemeral --ignore-user-config --sandbox"
        elif "--version" in cmd:
            data = b"codex-cli 1.0"
        else:
            self.calls.append((cmd, kwargs))
            eco = any("mcp_servers.eco.command" in x for x in cmd)
            if eco:
                config = next(x for x in cmd if x.startswith("mcp_servers.eco.args="))
                self.trace = Path(config.split("'--audit-trace','")[1].split("'")[0])

                def search(root, query, budget, meta, mode):
                    meta.update(search="rerank", chunks=["PRIVATE"])
                    return "PRIVATE"

                with patch.object(server, "search", search), patch.object(server.meter, "record"):
                    response = server.call("eco_context", dict(root=".", query="PRIVATE",
                                           search_mode="rerank"), self.trace)
                self.assertFalse(response["isError"])
                self.assertNotIn("PRIVATE", self.trace.read_text())
            data = stream(eco)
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

    def test_eco_only(self):
        self.args.eco_only = True
        ab.run(self.args, self.report)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.report["order"], ["eco"])
        self.assertEqual(self.report["eco"]["server"]["modes"]["rerank"], 1)
        self.assertNotIn("baseline", self.report)
        self.assertNotIn("comparison", self.report)
        self.assertFalse(self.trace.exists())
        self.assertTrue((self.args.answers_dir/"eco.md").is_file())
        summary = (self.args.answers_dir/"eco.json").read_text()
        self.assertNotIn("PRIVATE", summary)
        self.assertEqual(json.loads(summary)["metrics"], self.report["eco"])

    def test_hidden_header_needs_server_confirmation(self):
        row, _ = ab.parse(stream(True, "wrapped result"))
        self.assertEqual(row["mcp"]["eco_header_missing"], 1)
        trace = self.root / "trace"
        trace.touch()
        ab.verify_server(row, trace)
        self.assertIn("server_call_count_mismatch", ab.issues("eco", row))
        record = server.audit_record(dict(search="rerank", chunks=["PRIVATE"]), False)
        trace.write_text(json.dumps(record))
        ab.verify_server(row, trace)
        self.assertFalse(ab.issues("eco", row))

    def test_server_fallback_overrules_cli_header(self):
        row, _ = ab.parse(stream(True))
        trace = self.root / "trace"
        event = server.audit_record(dict(search="semantic", chunks=["PRIVATE"],
                                         fallback_reason="rank_TimeoutError"), False)
        trace.write_text(json.dumps(event))
        ab.verify_server(row, trace)
        self.assertEqual(row["server"]["fallbacks"], {"rank_TimeoutError": 1})
        self.assertIn("rerank_missing_or_fallback", ab.issues("eco", row))
        self.assertNotIn("PRIVATE", str(row))

    def test_discovery_and_other_servers(self):
        def event(name, tool):
            item = dict(type="mcp_tool_call", server=name, tool=tool, arguments="PRIVATE")
            return (json.dumps(dict(type="item.completed", item=item))+"\n").encode()
        raw = event("eco", "resources/list") + event("eco", "list_mcp_resource_templates")
        row, _ = ab.parse(raw + stream(True))
        self.assertEqual(row["mcp"]["discovery"], 2)
        self.assertNotIn("unexpected_mcp", ab.issues("eco", row))
        row, _ = ab.parse(event("PRIVATE", "resources/list") + stream(True))
        self.assertIn("unexpected_mcp", ab.issues("eco", row))
        self.assertNotIn("PRIVATE", str(row))

    def test_trace_failure_privacy(self):
        trace = self.root / "trace"
        response = server.call("eco_context", dict(root=".", query=123), trace)
        self.assertTrue(response["isError"])
        self.assertTrue(json.loads(trace.read_text())["failed"])
        record = server.audit_record(dict(search="PRIVATE", fallback_reason="PRIVATE"), True)
        self.assertNotIn("PRIVATE", str(record))

    def test_audit_tools(self):
        trace = self.root / "trace"
        tools = server.handle({"method": "tools/list"}, trace)["tools"]
        self.assertEqual([t["name"] for t in tools], ["eco_context"])
        with self.assertRaises(ValueError):
            server.handle({"method": "tools/call", "params": {"name": "eco_history"}}, trace)

    def test_scoped_policy(self):
        ab.run(self.args, self.report)
        (base, _), (eco, _) = self.calls
        key = "mcp_servers.eco.tools.eco_context.approval_mode='writes'"
        self.assertIn(key, eco)
        self.assertIn(key, self.config_cmd)
        self.assertNotIn(key, base)
        self.assertIn("approval_policy='never'", eco)
        self.assertNotIn("default_tools_approval_mode", str(eco))
        self.assertNotIn(b"tools/call", self.catalog_payload)
        self.assertNotIn(b"PRIVATE", self.catalog_payload)
        self.assertTrue(self.report["mcp_policy"]["live_call_verified"])

    def test_dry_policy_has_no_inference(self):
        self.args.run = False
        ab.run(self.args, self.report)
        self.assertTrue(self.report["mcp_policy"]["catalog_verified"])
        self.assertFalse(self.report["mcp_policy"]["live_call_verified"])
        self.assertFalse(self.calls)

    def test_missing_annotation_stops_before_both_arms(self):
        with patch.object(server, "handle", return_value={"tools": [{"name": "eco_context"}]}):
            with self.assertRaisesRegex(ab.Invalid, "annotations"):
                ab.run(self.args, self.report)
        self.assertFalse(self.calls)
        self.assertFalse(self.args.answers_dir.exists())

    def test_config_error_stops_before_both_arms(self):
        def reject(cmd, **kwargs):
            if cmd[1:3] == ["mcp", "get"]:
                return subprocess.CompletedProcess(cmd, 1, stderr=b"PRIVATE")
            return self.fake(cmd, **kwargs)
        with patch.object(ab.subprocess, "run", side_effect=reject):
            with self.assertRaisesRegex(ab.Invalid, "rejected the local MCP config"):
                ab.run(self.args, self.report)
        self.assertFalse(self.calls)
        self.assertNotIn("PRIVATE", str(self.report))

    def test_approval_error_before_dispatch(self):
        events = [json.loads(line) for line in stream(True).splitlines()]
        for event in events:
            item = event.get("item", {})
            if item.get("type") == "mcp_tool_call":
                item.update(status="failed", result=None, error={
                    "message": "MCP tool call requires approval, but approval policy is never PRIVATE"})
        row, _ = ab.parse("\n".join(map(json.dumps, events)).encode())
        trace = self.root / "trace.jsonl"
        trace.touch()
        server.handle({"method": "tools/list"}, trace)
        ab.verify_server(row, trace)
        self.assertEqual(ab.issues("eco", row),
                         ["approval_policy_never", "denied_before_server_call"])
        self.assertNotIn("PRIVATE", str(row))

    def test_only_audit_catalog_has_hints(self):
        msg = {"method": "tools/list"}
        catalog = server.handle(msg, self.root/"trace.jsonl")["tools"]
        self.assertEqual(catalog[0]["annotations"], dict(
            readOnlyHint=True, destructiveHint=False, openWorldHint=False))
        self.assertFalse(any("annotations" in t for t in server.handle(msg)["tools"]))

    def test_approval_labels(self):
        self.assertEqual(ab.audit_debug.category("user rejected MCP tool call"),
                         "approval_user_declined")
        self.assertEqual(ab.audit_debug.category("blocked by policy"), "approval_policy_blocked")
        self.assertNotEqual(ab.audit_debug.category("approval policy configured"), "approval_denied")
