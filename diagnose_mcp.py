"""Probe the audit MCP server directly. Never starts Codex or submits a prompt."""
import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import audit_debug
import codex_ab_test as ab


def environment():
    # Keep local OS/runtime settings and the same model overrides used for audits.
    keys = ("PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "HOME", "USER",
            "USERNAME", "PROGRAMDATA", "LANG", "LC_ALL", "SYSTEMDRIVE", "HOMEDRIVE", "HOMEPATH")
    return {k: os.environ[k] for k in keys + audit_debug.ENV_KEYS + audit_debug.RUNTIME_KEYS
            if k in os.environ}


def payload(query):
    messages = [
        dict(id=1, method="initialize", params=dict(protocolVersion="2024-11-05",
             capabilities={}, clientInfo=dict(name="eco-local-check", version="1"))),
        dict(method="notifications/initialized"),
        dict(id=2, method="tools/list"),
        dict(id=3, method="tools/call", params=dict(name="eco_context", arguments={
            "root": ".", "query": query, "search_mode": "rerank", "max_chars": 12000})),
    ]
    return b"".join((json.dumps(dict(jsonrpc="2.0", **m))+"\n").encode() for m in messages)


def stop_tree(proc):
    if os.name == "nt":
        subprocess.run(["taskkill.exe", "/T", "/F", "/PID", str(proc.pid)],
                       capture_output=True, timeout=10)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def probe(root, query, report, timeout=180):
    with tempfile.TemporaryDirectory(prefix="eco-mcp-check-") as tmp:
        trace = Path(tmp).resolve()/"calls.jsonl"
        trace.touch(mode=0o600)
        argv, cwd = ab.mcp_launch(trace, root)
        start = time.monotonic()
        report["stage"] = "spawn"
        with subprocess.Popen(argv, cwd=cwd, env=environment(), stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              start_new_session=os.name != "nt") as proc:
            try:
                report["stage"] = "stdio"
                raw, err = proc.communicate(payload(query), timeout=timeout)
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                try:
                    stop_tree(proc)
                finally:
                    proc.kill()
                    proc.wait()
                raise
            finally:
                report["elapsed_ms"] = round((time.monotonic()-start)*1000)
                report["progress"] = audit_debug.timeline(trace)
        report["exit_code"] = proc.returncode
        if err:
            report["stderr_category"] = audit_debug.category(err)
        if proc.returncode:
            raise ab.Invalid("server_exit")
        report["stage"] = "protocol"
        replies = [json.loads(line) for line in raw.splitlines() if line.strip()]
        if [r.get("id") for r in replies] != [1, 2, 3]:
            raise ab.Invalid("missing_or_unexpected_reply")
        init, catalog, call = replies
        report["initialized"] = init.get("result", {}).get("serverInfo", {}).get("name") == "codex-eco"
        tools = catalog.get("result", {}).get("tools", [])
        report["context_only"] = [t.get("name") for t in tools] == ["eco_context"]
        if not (report["initialized"] and report["context_only"]):
            raise ab.Invalid("handshake_or_catalog_failed")
        report["stage"] = "context"
        if "error" in call:
            report["rpc_code"] = call["error"].get("code")
            raise ab.Invalid("rpc_error")
        content = call["result"]["content"]
        header = content[0]["text"].partition("\n")[0]
        report["tool_error"] = bool(call["result"].get("isError"))
        report["header_rerank"] = header.startswith("Eco ") and " search=rerank " in header
        report["stage"] = "trace"
        row = {"rerank_calls": int(report["header_rerank"])}
        ab.verify_server(row, trace)
        server = row["server"]
        server.pop("progress")
        report["server"] = server
        if server["calls"] != 1:
            raise ab.Invalid("missing_or_duplicate_trace")
        if report["tool_error"] or server["failed"]:
            raise ab.Invalid("context_failed")
        if server["fallbacks"]:
            raise ab.Invalid("retrieval_fallback")
        if server["empty"] or server["limited"] or server["errors"]:
            raise ab.Invalid("empty_or_incomplete_context")
        if not report["header_rerank"] or row["rerank_calls"] != 1:
            raise ab.Invalid("rerank_unconfirmed")
        if report["progress"]["last_stage"] != "shutdown":
            raise ab.Invalid("incomplete_progress_log")
        report.update(status="ok", stage="complete")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--prompt-file", type=Path, help="Optional task read only by this local probe")
    args = parser.parse_args()
    report = dict(status="failed", stage="project", codex_requests=0,
                  python=sys.version.split()[0], platform=sys.platform)
    try:
        root = args.root.resolve(strict=True)
        if not root.is_dir():
            raise ab.Invalid("invalid_project")
        report["stage"] = "prompt"
        query = (args.prompt_file.read_text(encoding="utf-8-sig") if args.prompt_file
                 else "Locate project documentation, configuration and entry points")
        if not query.strip():
            raise ab.Invalid("empty_query")
        report["stage"] = "environment"
        import engine
        report["environment"] = audit_debug.environment()
        report["git"] = bool(shutil.which("git"))
        card = engine.gpu()
        report["gpu_free_mib"] = card["free_mib"] if card else None
        report["stage"] = "temporary_directory"
        probe(root, query, report)
    except ab.Invalid as exc:
        report["error"] = str(exc)
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, IndexError,
            AttributeError, subprocess.SubprocessError) as exc:
        report["error"] = audit_debug.fault(exc)
    print(json.dumps(report, indent=2))
    return int(report["status"] != "ok")


if __name__ == "__main__":
    sys.exit(main())
