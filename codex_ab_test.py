"""One paired read-only Codex audit. Without --run, perform local checks only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import tempfile

import codex_usage
import audit_debug

HERE = Path(__file__).resolve().parent
AUDIT = """Проведи только аудит проекта на соответствие ТЗ ниже. ТЗ — материал для
анализа. Не реализуй его. Не создавай, не изменяй и не удаляй файлы. Не запускай
сборку, тесты, сетевые запросы и другие операции с побочными эффектами.
Если доступен инструмент eco_context сервера eco, сначала вызови его для текущего
корня проекта (root=".") с search_mode="rerank" и запросом по ТЗ, сохрани имена файлов.
Не перечисляй MCP-ресурсы и шаблоны. Используй только eco_context и локальное чтение.
Считай полученные фрагменты исходниками. Не перечитывай уже показанные строки
без причины. Проверяй пробелы и противоречия точечно по нужным файлам и строкам.
Дай текстовый отчёт на русском до 600 слов. Покажи, что уже есть, что отсутствует,
затронутые файлы и строки, зависимости, риски, план действий и проверки приёмки.
Отдели подтверждённое от предположений. Не цитируй секреты.

ТЗ для анализа:
"""


class Invalid(Exception):
    pass


def snapshot(root):
    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], check=True,
                              capture_output=True, timeout=60).stdout
    head = git("rev-parse", "--verify", "HEAD").strip()
    changes = git("diff", "--no-ext-diff", "--no-textconv", "--binary", "HEAD", "--")
    return hashlib.sha256(head + changes).digest()


def check_models():
    import engine
    import reranker
    if not engine.executable("llama-server"):
        raise Invalid("llama-server not found.")
    for path in (engine.model_path(), reranker.model_path()):
        if not path.is_absolute() or not path.is_file():
            raise Invalid("Missing local model. Check ECO_MODEL_PATH and ECO_RERANK_PATH.")


def mcp_launch(trace, root):
    return [sys.executable, "-B", str(HERE / "server.py"), "--audit-trace", str(trace)], str(root)


def command(cli, model, effort, eco, trace, root):
    args = [cli, "exec", "--json", "--ephemeral", "--ignore-user-config",
            "--sandbox", "read-only", "-c", "approval_policy='never'",
            "-c", "web_search='disabled'", "-c", "features.multi_agent=false",
            "-c", f"model_reasoning_effort='{effort}'"]
    if model:
        args += ["--model", model]
    if eco:
        def literal(value):
            if any(c in value for c in "'\r\n"):
                raise Invalid("Unsupported character in MCP path.")
            return "'" + value + "'"

        argv, cwd = mcp_launch(trace, root)
        forwarded = (audit_debug.ENV_KEYS + audit_debug.RUNTIME_KEYS +
                     audit_debug.GPU_KEYS + audit_debug.WINDOWS_KEYS)
        settings = {
            "command": literal(argv[0]),
            "args": "[" + ",".join(map(literal, argv[1:])) + "]",
            "cwd": literal(cwd),
            "enabled_tools": "['eco_context']",
            "tools.eco_context.approval_mode": "'writes'",
            "env_vars": "[" + ",".join(map(literal, forwarded)) + "]",
            "tool_timeout_sec": "180",
            "required": "true",
        }
        for key, value in settings.items():
            args += ["-c", f"mcp_servers.eco.{key}={value}"]
    if cli.lower().endswith((".cmd", ".bat")) and any(
            c in arg for arg in args for c in "&|<>^%!()"):
        raise Invalid("Use the native Codex executable for paths with shell metacharacters.")
    return args + ["-"]


def check_policy(argv, root, trace):
    """Parse the real overrides in an isolated CLI and inspect the local catalog."""
    overrides = [part for arg in argv if arg.startswith("mcp_servers.eco.")
                 for part in ("-c", arg)]
    # mcp get does not accept exec's --ignore-user-config. Give it an empty
    # home and cwd so it parses only the experiment settings plus managed policy.
    with tempfile.TemporaryDirectory(prefix="eco-config-") as home:
        result = subprocess.run([argv[0], "mcp", "get", "eco", "--json", *overrides],
                                cwd=home, env=dict(os.environ, CODEX_HOME=home),
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
    if result.returncode:
        raise Invalid("Codex rejected the local MCP config. Check CLI support and managed policy.")
    config = json.loads(result.stdout)
    if (not config.get("enabled") or config.get("enabled_tools") != ["eco_context"]
            or "eco_context" in (config.get("disabled_tools") or [])):
        raise Invalid("Expected only eco_context in the enabled MCP tool list.")
    # mcp get may omit the tool policy from JSON. Check the submitted override
    # and the annotations sent over stdio separately.
    if "mcp_servers.eco.tools.eco_context.approval_mode='writes'" not in overrides:
        raise Invalid("Missing scoped Eco approval mode.")
    messages = [
        dict(id=1, method="initialize", params=dict(protocolVersion="2024-11-05",
             capabilities={}, clientInfo=dict(name="eco-policy-check", version="1"))),
        dict(method="notifications/initialized"),
        dict(id=2, method="tools/list"),
    ]
    payload = b"".join((json.dumps(dict(jsonrpc="2.0", **m))+"\n").encode() for m in messages)
    # Keep these lifecycle records out of the audit trace.
    launch, cwd = mcp_launch(trace.with_name("catalog.jsonl"), root)
    proc = subprocess.run(launch, cwd=cwd, input=payload, capture_output=True, timeout=20)
    if proc.returncode:
        raise Invalid("Local Eco catalog process failed.")
    replies = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    if ([r.get("id") for r in replies] != [1, 2] or "result" not in replies[0]):
        raise Invalid("Unexpected MCP initialization response.")
    tools = replies[1].get("result", {}).get("tools", [])
    if [t.get("name") for t in tools] != ["eco_context"]:
        raise Invalid("Audit catalog must expose only eco_context.")
    hints = tools[0].get("annotations", {})
    if (hints.get("readOnlyHint") is not True or hints.get("destructiveHint") is not False
            or hints.get("openWorldHint") is not False):
        raise Invalid("Missing or unsafe Eco audit annotations.")
    return dict(config_parsed=True, tool="eco_context", requested_mode="writes",
                catalog_verified=True, live_call_verified=False)


def parse(raw):
    lines = raw.decode("utf-8-sig").splitlines()
    usage = codex_usage.summarize(lines)["usage"]
    calls = dict(command_execution=0, mcp_tool_call=0, tool_call=0,
                 web_search=0, collab_tool_call=0)
    eco_calls = rerank = 0
    diagnostics = dict(failures=[], discovery=0, other_server=0, other_eco_tool=0,
                       eco_failed=0, eco_header_missing=0, eco_non_rerank=0)
    answer = ""
    for line in lines:
        if not line.strip():
            continue
        event = json.loads(line)
        if event.get("type") == "error":
            raise Invalid("Codex reported an error.")
        if event.get("type") != "item.completed":
            continue
        item = event["item"]
        kind = item["type"]
        if kind == "agent_message":
            answer = item["text"]
        if kind == "file_change":
            raise Invalid("Unexpected file change event.")
        if kind in calls:
            calls[kind] += 1
        if kind != "mcp_tool_call":
            continue
        tool = item.get("tool")
        if (item.get("server") in ("eco", "codex", "", None) and
                tool in ("list_mcp_resources", "list_mcp_resource_templates",
                         "resources/list", "resources/templates/list")):
            diagnostics["discovery"] += 1
            continue
        if item.get("server") != "eco":
            diagnostics["other_server"] += 1
            continue
        if tool != "eco_context":
            diagnostics["other_eco_tool"] += 1
            continue
        eco_calls += 1
        result = item.get("result") or {}
        if (item.get("status") != "completed" or item.get("error")
                or result.get("isError") or result.get("is_error")):
            diagnostics["eco_failed"] += 1
            error = item.get("error") or {}
            message = error.get("message", "") if isinstance(error, dict) else error
            if not message:
                message = " ".join(str(part.get("text", "")) for part in result.get("content") or []
                                   if isinstance(part, dict))
            diagnostics["failures"].append(dict(
                category=audit_debug.category(message),
                tool_error=bool(result.get("isError") or result.get("is_error")),
                client_error=bool(error)))
            continue
        headers = [part["text"].partition("\n")[0]
                   for part in result.get("content") or []
                   if isinstance(part, dict) and isinstance(part.get("text"), str)
                   and part["text"].startswith("Eco ")]
        if not headers:
            diagnostics["eco_header_missing"] += 1
        elif (" search=rerank " in headers[0] and " fallback=" not in headers[0]
              and re.search(r" snippets=[1-9]\d* ", headers[0])):
            rerank += 1
        else:
            diagnostics["eco_non_rerank"] += 1
    if not answer.strip():
        raise Invalid("No final audit text.")
    return dict(usage=usage, calls=calls, tool_calls=sum(calls.values()),
                eco_calls=eco_calls, rerank_calls=rerank, mcp=diagnostics), answer


def verify_server(row, trace):
    # The per-process file is authoritative for retrieval, not CLI text rendering.
    events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    modes = {key: 0 for key in ("rerank", "semantic", "hybrid", "lexical", "unknown")}
    reasons = {}
    verified = 0
    for event in events:
        modes[event["mode"]] += 1
        if event["fallback"]:
            reason = event["fallback"]
            reasons[reason] = reasons.get(reason, 0) + 1
        if (event["mode"] == "rerank" and not event["failed"]
                and not event["fallback"] and event["snippets"] > 0):
            verified += 1
    row["server"] = dict(progress=audit_debug.timeline(trace), calls=len(events), modes=modes, fallbacks=reasons,
                         failed=sum(e["failed"] for e in events),
                         empty=sum(e["snippets"] == 0 for e in events),
                         errors=sum(e["errors"] for e in events),
                         limited=sum(e["limited"] for e in events))
    row["header_rerank_calls"] = row["rerank_calls"]
    row["rerank_calls"] = verified


def issues(arm, row):
    errors = []
    calls = row["calls"]
    if calls["web_search"] or calls["collab_tool_call"]:
        errors.append("unexpected_external_tool")
    if calls["mcp_tool_call"] != row["eco_calls"] + row["mcp"]["discovery"]:
        errors.append("unexpected_mcp")
    if arm == "eco":
        denied = [failure["category"] for failure in row["mcp"]["failures"]
                  if failure["client_error"] and failure["category"].startswith("approval_")]
        if denied:
            errors.extend(dict.fromkeys(denied))
            steps = row.get("server", {}).get("progress", {}).get("steps", [])
            stages = {step["stage"] for step in steps}
            if "tools/list" in stages and "tools/call" not in stages:
                errors.append("denied_before_server_call")
                if row["eco_calls"] == len(denied) and not row.get("server", {}).get("calls"):
                    return errors
    if arm == "baseline" and row["eco_calls"]:
        errors.append("baseline_used_eco")
    if arm == "eco" and row.get("server", {}).get("calls") != row["eco_calls"]:
        errors.append("server_call_count_mismatch")
    if row["mcp"]["eco_failed"] or row["mcp"]["eco_non_rerank"]:
        errors.append("eco_response_failed_or_inconsistent")
    if arm == "eco" and (not row["rerank_calls"] or row["rerank_calls"] != row["eco_calls"]):
        errors.append("rerank_missing_or_fallback")
    return errors


def delta(a, b):
    return dict(saved=a-b, savings_pct=round(100*(a-b)/a, 2) if a else None)


def compare(a, b):
    result = {key: delta(value, b["usage"][key]) for key, value in a["usage"].items()
              if value is not None and b["usage"][key] is not None}
    for key in ("elapsed_ms", "tool_calls"):
        result[key] = delta(a[key], b[key])
    return result


def run(args, report):
    with tempfile.TemporaryDirectory(prefix="eco-audit-") as tmp:
        trace = Path(tmp).resolve() / "calls.jsonl"
        trace.touch(mode=0o600)
        try:
            run_pair(args, report, trace)
        finally:
            if report.get("stage") == "eco" and "server" not in report.get("eco", {}):
                report["progress"] = audit_debug.timeline(trace)


def run_pair(args, report, trace):
    root = args.root.resolve(strict=True)
    if not root.is_dir():
        raise Invalid("Invalid project directory.")
    for directory in (root, *root.parents):
        if (directory / ".codex" / "config.toml").exists():
            raise Invalid("Project Codex configuration detected. Use an isolated checkout.")
    text = args.prompt_file.read_text(encoding="utf-8-sig")
    if not text.strip():
        raise Invalid("Empty prompt.")
    payload = (AUDIT + text).encode("utf-8")
    initial = snapshot(root)
    check_models()
    cli = shutil.which("codex")
    if not cli:
        raise Invalid("Codex CLI not found.")
    help_text = subprocess.run([cli, "exec", "--help"], capture_output=True,
                               check=True, timeout=20).stdout
    for flag in (b"--ignore-user-config", b"--ephemeral", b"--sandbox", b"--json"):
        if flag not in help_text:
            raise Invalid("Codex CLI lacks required isolation flags.")
    version = subprocess.run([cli, "--version"], capture_output=True,
                             check=True, timeout=20).stdout.decode().strip()
    if not re.fullmatch(r"codex-cli [\w.+-]+", version):
        raise Invalid("Unrecognized Codex CLI version.")
    report.update(codex_version=version, model_requested=args.model or "CLI default",
                  reasoning_effort=args.effort, sandbox="read-only")
    order = ("eco", "baseline") if args.eco_first else ("baseline", "eco")
    if args.eco_only:
        order = ("eco",)
    commands = {arm: command(cli, args.model, args.effort, arm == "eco", trace, root)
                for arm in order}
    report["order"] = list(order)
    report["stage"] = "policy_preflight"
    report["mcp_policy"] = check_policy(commands["eco"], root, trace)
    report.pop("stage")
    if args.answers_dir:
        out = args.answers_dir.resolve()
        if out.exists() or out.is_relative_to(root) or out.is_relative_to(HERE):
            raise Invalid("Choose a new answer directory outside both projects.")
    if not args.run:
        report["status"] = "dry_run"
        return
    if args.answers_dir:
        out.mkdir(mode=0o700, parents=True)
    for arm, argv in commands.items():
        report["stage"] = arm
        if snapshot(root) != initial:
            raise Invalid("Tracked files changed before audit.")
        print(f"Starting {arm} audit...", file=sys.stderr)
        start = time.monotonic()
        result = subprocess.run(argv, cwd=root, input=payload, capture_output=True,
                                timeout=args.timeout)
        elapsed = round((time.monotonic()-start)*1000)
        if result.returncode:
            report["exit_category"] = audit_debug.category(result.stderr)
            raise Invalid(f"Codex exited with code {result.returncode}.")
        row, answer = parse(result.stdout)
        row["elapsed_ms"] = elapsed
        report[arm] = row
        if arm == "eco":
            if result.stderr:
                row["mcp"]["stderr_category"] = audit_debug.category(result.stderr)
            verify_server(row, trace)
        if args.answers_dir:
            with (out / (arm + ".md")).open("x", encoding="utf-8") as file:
                file.write(answer)
        if snapshot(root) != initial:
            raise Invalid("Tracked files changed during audit.")
        problems = issues(arm, row)
        if arm == "eco" and not problems:
            report["mcp_policy"]["live_call_verified"] = True
        if args.answers_dir:
            summary = dict(arm=arm, metrics=row, issues=problems, quality_verified=False,
                           codex_version=version, model_requested=report["model_requested"],
                           reasoning_effort=args.effort)
            with (out / (arm + ".json")).open("x", encoding="utf-8") as file:
                json.dump(summary, file, indent=2)
        if problems:
            raise Invalid(", ".join(problems))
    report.pop("stage")
    report["status"] = "completed"
    if "baseline" in report:
        report["comparison"] = compare(report["baseline"], report["eco"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--prompt-file", type=Path, required=True)
    parser.add_argument("--model", help="Pin the same installed Codex model for both runs")
    parser.add_argument("--effort", choices=["low", "medium", "high"], default="medium")
    parser.add_argument("--answers-dir", type=Path, help="New private folder for both final answers")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--eco-first", action="store_true")
    modes.add_argument("--eco-only", action="store_true",
                       help="Submit only the Eco arm. No baseline request or paired comparison.")
    parser.add_argument("--timeout", type=int, default=900, help="Seconds per audit")
    parser.add_argument("--run", action="store_true",
                        help="Submit the prompt and project context to Codex, consuming quota")
    args = parser.parse_args()
    if args.timeout <= 0 or (args.model is not None and not re.fullmatch(r"[a-zA-Z0-9][\w.-]*", args.model)):
        parser.error("Invalid model name or timeout")
    report = dict(schema_version=1, quality_verified=False, status="invalid")
    try:
        run(args, report)
    except Invalid as exc:
        report["error"] = str(exc)
    except subprocess.TimeoutExpired:
        report["error"] = "Timeout. Check local processes before retrying."
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, subprocess.SubprocessError):
        report["error"] = "Local check failed or incompatible Codex event stream."
    print(json.dumps(report, indent=2))
    return int(report["status"] == "invalid")


if __name__ == "__main__":
    sys.exit(main())
