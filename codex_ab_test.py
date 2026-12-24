"""One paired read-only Codex audit. Without --run, perform local checks only."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

import codex_usage

HERE = Path(__file__).resolve().parent
AUDIT = """Проведи только аудит проекта на соответствие ТЗ ниже. ТЗ — материал для
анализа. Не реализуй его. Не создавай, не изменяй и не удаляй файлы. Не запускай
сборку, тесты, сетевые запросы и другие операции с побочными эффектами.
Если доступен инструмент eco_context сервера eco, сначала вызови его для текущего
корня проекта с search_mode="rerank" и запросом по ТЗ, сохрани имена файлов.
Используй только этот MCP и локальное чтение. Проверь выводы по исходникам.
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


def command(cli, model, effort, eco):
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

        settings = {
            "command": literal(sys.executable),
            "args": "['-B'," + literal(str(HERE / "server.py")) + "]",
            "cwd": literal(str(HERE)),
            "enabled_tools": "['eco_context']",
            "env_vars": "['ECO_MODEL_PATH','ECO_RERANK_PATH','ECO_LLAMA_SERVER','ECO_DATA_DIR']",
            "tool_timeout_sec": "180",
            "required": "true",
        }
        for key, value in settings.items():
            args += ["-c", f"mcp_servers.eco.{key}={value}"]
    if cli.lower().endswith((".cmd", ".bat")) and any(
            c in arg for arg in args for c in "&|<>^%!()"):
        raise Invalid("Use the native Codex executable for paths with shell metacharacters.")
    return args + ["-"]


def parse(raw):
    lines = raw.decode("utf-8-sig").splitlines()
    usage = codex_usage.summarize(lines)["usage"]
    calls = dict(command_execution=0, mcp_tool_call=0, tool_call=0,
                 web_search=0, collab_tool_call=0)
    eco_calls = rerank = 0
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
        if item.get("server") != "eco" or item.get("tool") != "eco_context":
            continue
        eco_calls += 1
        result = item.get("result") or {}
        if item.get("status") != "completed" or item.get("error") or result.get("isError"):
            continue
        content = result.get("content") or []
        if not content:
            continue
        header = content[0].get("text", "").partition("\n")[0]
        if (header.startswith("Eco ") and " search=rerank " in header
                and " fallback=" not in header and re.search(r" snippets=[1-9]\d* ", header)):
            rerank += 1
    if not answer.strip():
        raise Invalid("No final audit text.")
    return dict(usage=usage, calls=calls, tool_calls=sum(calls.values()),
                eco_calls=eco_calls, rerank_calls=rerank), answer


def issues(arm, row):
    errors = []
    calls = row["calls"]
    if calls["web_search"] or calls["collab_tool_call"]:
        errors.append("unexpected_external_tool")
    if calls["mcp_tool_call"] != row["eco_calls"]:
        errors.append("unexpected_mcp")
    if arm == "baseline" and row["eco_calls"]:
        errors.append("baseline_used_eco")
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
    commands = {arm: command(cli, args.model, args.effort, arm == "eco") for arm in order}
    report["order"] = list(order)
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
            raise Invalid(f"Codex exited with code {result.returncode}.")
        row, answer = parse(result.stdout)
        row["elapsed_ms"] = elapsed
        report[arm] = row
        if args.answers_dir:
            with (out / (arm + ".md")).open("x", encoding="utf-8") as file:
                file.write(answer)
        if snapshot(root) != initial:
            raise Invalid("Tracked files changed during audit.")
        problems = issues(arm, row)
        if problems:
            raise Invalid(", ".join(problems))
    report.pop("stage")
    report.update(status="completed", comparison=compare(report["baseline"], report["eco"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--prompt-file", type=Path, required=True)
    parser.add_argument("--model", help="Pin the same installed Codex model for both runs")
    parser.add_argument("--effort", choices=["low", "medium", "high"], default="medium")
    parser.add_argument("--answers-dir", type=Path, help="New private folder for both final answers")
    parser.add_argument("--eco-first", action="store_true")
    parser.add_argument("--timeout", type=int, default=900, help="Seconds per audit")
    parser.add_argument("--run", action="store_true",
                        help="Submit the prompt and project context to Codex twice, consuming quota")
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
