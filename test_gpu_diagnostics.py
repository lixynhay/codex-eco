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
import engine


class GPUChecks(unittest.TestCase):
    def probe(self, code, stdout="", stderr=""):
        result = subprocess.CompletedProcess([], code, stdout, stderr)
        with patch.object(engine, "executable", return_value=sys.executable), patch.object(
                subprocess, "run", return_value=result) as run:
            card, info = engine.gpu_probe()
        self.assertEqual(run.call_args.kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(run.call_args.kwargs["cwd"], str(Path(sys.executable).parent))
        self.assertEqual(info["exit_code"], code)
        self.assertGreaterEqual(info["elapsed_ms"], 0)
        self.assertNotIn("PRIVATE", json.dumps(info))
        return card, info

    def test_driver_output(self):
        card, info = self.probe(0, "PRIVATE, RTX, 6548, 8188\r\n", "PRIVATE")
        self.assertEqual(card["free_mib"], 6548)
        self.assertEqual(info["status"], "ok")
        self.assertTrue(info["stderr_present"])

    def test_driver_failure(self):
        for code, out, err, expected in (
                (12, "", "PRIVATE", "nvml_missing"),
                (9, "PRIVATE", "", "driver_unavailable"),
                (255, "Failed to initialize NVML: PRIVATE", "", "nvml_init_failed"),
                (4, "", "PRIVATE", "permission_denied"),
                (0, "PRIVATE, [N/A], 8192", "", "memory_unavailable"),
                (0, "PRIVATE, 200, 100", "", "invalid_output"),
                (1, "PRIVATE", "", "nonzero_exit")):
            with self.subTest(expected=expected):
                card, info = self.probe(code, out, err)
                self.assertIsNone(card)
                self.assertEqual(info["status"], expected)

    def test_trace_distinguishes_timeout_and_launch_error(self):
        for exc, reason in ((subprocess.TimeoutExpired("PRIVATE", 4), "timeout"),
                            (PermissionError(13, "PRIVATE"), "launch_failed")):
            with tempfile.TemporaryDirectory() as tmp, patch.object(
                    engine, "executable", return_value=sys.executable), patch.object(
                    subprocess, "run", side_effect=exc):
                trace = Path(tmp)/"test.jsonl"
                token = audit_debug.ACTIVE.set(trace)
                try:
                    self.assertIsNone(engine.gpu())
                finally:
                    audit_debug.ACTIVE.reset(token)
                step = audit_debug.timeline(trace)["steps"][0]
                self.assertEqual(step["stage"], "nvidia_smi")
                self.assertEqual(step["status"], reason)
                self.assertNotIn("PRIVATE", str(step))

    def test_forwarding_without_unrelated_variables(self):
        with patch.dict(os.environ, PROGRAMFILES="PRIVATE", NVIDIA_VISIBLE_DEVICES="0",
                        NVIDIA_PRIVATE_KEY="PRIVATE"):
            current = diag.environment()
            previous = diag.environment(legacy=True)
            self.assertNotIn("NVIDIA_PRIVATE_KEY", current)
            self.assertNotIn("PROGRAMFILES", previous)
            self.assertEqual(current["PROGRAMFILES"], "PRIVATE")
            command = ab.command("codex", None, "medium", True, Path("trace"), Path("."))
            forwarded = next(x for x in command if x.startswith("mcp_servers.eco.env_vars="))
            for key in ("PROGRAMFILES", "NVIDIA_VISIBLE_DEVICES"):
                self.assertIn(key, forwarded)
                self.assertIn(key, current)
            self.assertNotIn("PRIVATE", forwarded)

    def test_comparison(self):
        def fake(cmd, **kwargs):
            status = "ok" if "PROGRAMFILES" in kwargs["env"] else "nvml_missing"
            return subprocess.CompletedProcess(cmd, 0, json.dumps(dict(status=status)).encode())
        report = {"gpu_checks": {"parent": {"status": "ok"}}}
        with patch.dict(os.environ, PROGRAMFILES="PRIVATE"), patch.object(subprocess, "run", fake):
            diag.compare_gpu(Path("."), report)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["gpu_checks"]["previous_env"]["status"], "nvml_missing")
        self.assertNotIn("PRIVATE", str(report))

    def test_real_children_no_driver_on_path(self):
        report = {"gpu_checks": {"parent": {"status": "ok"}}}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, PATH=tmp):
            diag.compare_gpu(Path(tmp), report)
        self.assertEqual(report["error"], "child_gpu_failed")
        self.assertEqual(report["gpu_checks"]["mcp_env"]["status"], "not_found")
