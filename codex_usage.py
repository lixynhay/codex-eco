"""Read one codex exec --json capture locally; emit aggregate counts only."""
import argparse
import json
from pathlib import Path

REQUIRED = ("input_tokens", "cached_input_tokens", "output_tokens")
OPTIONAL = ("reasoning_output_tokens", "cache_write_input_tokens")


def summarize(lines):
    usage = None
    failed = False
    for line in lines:
        if not line.strip():
            continue
        event = json.loads(line)
        if not isinstance(event, dict):
            raise ValueError("Expected JSON event object")
        kind = event.get("type")
        if kind == "turn.failed":
            failed = True
        if kind != "turn.completed":
            continue
        if usage is not None:
            raise ValueError("Expected exactly one completed turn per capture")
        raw = event.get("usage")
        if not isinstance(raw, dict):
            raise ValueError("Missing usage")
        usage = {}
        for key in REQUIRED + OPTIONAL:
            value = raw.get(key)
            if value is None and key in OPTIONAL:
                usage[key] = None
            elif type(value) is not int or value < 0:
                raise ValueError("Invalid token counter: " + key)
            else:
                usage[key] = value
        if usage["cached_input_tokens"] > usage["input_tokens"]:
            raise ValueError("Cached input exceeds input")
        if usage["reasoning_output_tokens"] is not None and usage["reasoning_output_tokens"] > usage["output_tokens"]:
            raise ValueError("Reasoning exceeds output")
    if failed or usage is None:
        raise ValueError("Capture does not contain one successful completed turn")
    usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]
    usage["uncached_input_tokens"] = usage["input_tokens"] - usage["cached_input_tokens"]
    return {"schema_version": 1, "source": "codex_exec_json", "usage": usage,
            "task_success_verified": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    args = parser.parse_args()
    try:
        with args.capture.open(encoding="utf-8-sig") as stream:
            result = summarize(stream)
    except (OSError, ValueError) as exc:
        # Never echo raw event text or source paths.
        parser.exit(1, "Invalid or unreadable Codex capture.\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
