"""Fixed diagnostic categories. Never persist free-form messages or tool arguments."""
from contextvars import ContextVar
import json
import os
import time

ENV_KEYS = ("ECO_MODEL_PATH", "ECO_RERANK_PATH", "ECO_LLAMA_SERVER", "ECO_DATA_DIR")
RUNTIME_KEYS = ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "TEMP", "TMP", "TMPDIR",
                "LD_LIBRARY_PATH", "CUDA_PATH", "CUDA_VISIBLE_DEVICES")
# Explicit names only. Do not copy unrelated environment variables or credentials.
GPU_KEYS = ("PROGRAMFILES", "PROGRAMW6432", "COMMONPROGRAMFILES", "COMMONPROGRAMW6432",
            "PROCESSOR_ARCHITECTURE", "PROCESSOR_ARCHITEW6432", "NUMBER_OF_PROCESSORS",
            "OS", "NVIDIA_VISIBLE_DEVICES", "NVIDIA_DRIVER_CAPABILITIES",
            "CUDA_DEVICE_ORDER", "CUDA_CACHE_PATH")
WINDOWS_KEYS = ("SYSTEMROOT", "WINDIR", "COMSPEC", "PROGRAMDATA", "SYSTEMDRIVE",
                "PATHEXT", "HOMEDRIVE", "HOMEPATH", "USERNAME")
ACTIVE = ContextVar("audit_trace", default=None)
STAGES = ("nvidia_smi", "embedding_verify", "embedding_gpu", "embedding_spawn", "embedding_ready",
          "rerank_verify", "rerank_gpu", "rerank_spawn", "rerank_ready", "tokenizer",
          "self_test", "scoring", "startup", "initialize", "tools/list", "tools/call", "validate", "root",
          "scan", "semantic", "rerank", "telemetry", "trace_write", "trace_saved",
          "reply", "shutdown")
START = time.monotonic()


def category(message):
    text = str(message).lower()
    for tag, fragments in (
        ("root_mismatch", ("audit root must match",)),
        ("invalid_arguments", ("invalid params", "invalid arguments", "expected string",
                               "expected integer", "unknown tool", "invalid input")),
        ("approval_policy_never", ("approval policy is never", "approval_policy=never")),
        ("approval_user_declined", ("user rejected", "user declined")),
        ("approval_policy_blocked", ("blocked by policy", "disabled by policy",
                                     "not allowed by policy", "blocked by admin")),
        ("approval_denied", ("requires approval", "approval denied", "declined",
                             "rejected", "not allowed", "approval required")),
        ("permission_denied", ("permission denied", "access is denied", "read-only file system")),
        ("timeout", ("timed out", "timeout", "deadline exceeded", "time limit")),
        ("cancelled", ("cancelled", "canceled")),
        ("transport_closed", ("transport closed", "connection closed", "broken pipe", "unexpected eof")),
        ("mcp_unavailable", ("unknown mcp server", "failed to start", "server unavailable", "handshake")),
        ("tool_unavailable", ("tool not found", "unknown tool name", "no such tool")),
        ("llama_server_missing", ("set eco_llama_server", "llama-server not found")),
        ("not_found", ("no such file", "cannot find the file", "not found")),
        ("checksum_mismatch", ("sha-256 mismatch",)),
        ("invalid_gguf", ("gguf header",)),
        ("gpu_unavailable", ("need gpu", "insufficient free gpu")),
        ("model_missing", ("missing local model", "set eco_rerank_path")),
        ("server_exited", ("llama-server exited", "reranker exited")),
        ("self_test_failed", ("relevance check failed",)),
        ("git_enumeration", ("git enumeration", "install git")),
        ("cache_unavailable", ("unable to open database", "database is locked")),
        ("invalid_vector", ("invalid vector", "dimensional vector")),
        ("prompt_truncated", ("prompt truncated",)),
        ("no_probabilities", ("probabilities", "no top_probs")),
    ):
        if any(fragment in text for fragment in fragments):
            return tag
    if isinstance(message, TimeoutError):
        return "timeout"
    if isinstance(message, PermissionError):
        return "permission_denied"
    return "unclassified"


def fault(exc):
    names = {"TimeoutError", "PermissionError", "FileNotFoundError", "OSError",
             "ValueError", "TypeError", "KeyError", "RuntimeError", "MemoryError",
             "OperationalError", "ConnectionRefusedError", "BrokenPipeError", "TimeoutExpired"}
    name = type(exc).__name__
    info = {"kind": name if name in names else "other", "category": category(exc)}
    for key in ("errno", "winerror"):
        value = getattr(exc, key, None)
        if type(value) is int:
            info[key] = value
    return info


def phase(stage, **metrics):
    mark(ACTIVE.get(), stage, **metrics)


def mark(trace, stage, **metrics):
    if trace is None:
        return
    if stage not in STAGES:
        raise ValueError("Invalid trace stage")
    entry = dict(stage=stage, at_ms=round((time.monotonic()-START)*1000), **metrics)
    try:
        with trace.with_suffix(".steps").open("a", encoding="utf-8") as stream:
            print(json.dumps(entry), file=stream)
    except OSError:
        # Keep the independent final call record usable if the side log fails.
        pass


def timeline(trace):
    try:
        lines = trace.with_suffix(".steps").read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return {"last_stage": "no_progress_record", "steps": []}
    except OSError as exc:
        return {"last_stage": "trace_unreadable", "error": fault(exc)}
    steps = []
    for line in lines:
        try:
            event = json.loads(line)
            if event["stage"] in STAGES:
                steps.append(event)
        except (ValueError, KeyError, TypeError):
            return {"last_stage": "incomplete_trace", "steps": steps}
    return {"last_stage": steps[-1]["stage"] if steps else "no_progress_record", "steps": steps}


def environment():
    import engine
    import reranker
    return dict(overrides={key: bool(os.getenv(key)) for key in ENV_KEYS},
                llama_server=bool(engine.executable("llama-server")),
                nvidia_smi=bool(engine.executable("nvidia-smi")),
                embedding_file=engine.model_path().is_file(),
                reranker_file=reranker.model_path().is_file())
