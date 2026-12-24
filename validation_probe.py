"""Opt-in local hardware smoke test using only a synthetic Git fixture."""
import json
import platform
import statistics
import math
import subprocess
import tempfile
import time
from pathlib import Path

import engine
from benchmark import working_set
import reranker
import server


def command_output(args):
    try:
        return subprocess.check_output(args, stderr=subprocess.STDOUT,
                                       timeout=10, text=True, errors="replace").strip()
    except (OSError, subprocess.SubprocessError):
        return None


def summarize(samples):
    ordered = sorted(samples)
    return dict(count=len(ordered), median_ms=round(statistics.median(ordered), 2),
                p95_ms=round(ordered[math.ceil(.95 * len(ordered)) - 1], 2))


def run():
    exe = engine.executable("llama-server")
    smi = engine.executable("nvidia-smi")
    report = dict(schema_version=1, python=platform.python_version(),
                  os=platform.system(), os_release=platform.release(),
                  machine=platform.machine(), processor=platform.processor(),
                  git_commit=command_output(["git", "-C", str(Path(__file__).resolve().parent), "rev-parse", "HEAD"]),
                  llama_version=command_output([exe, "--version"]) if exe else None,
                  driver=command_output([smi, "-i", "0", "--query-gpu=driver_version",
                                         "--format=csv,noheader"]) if smi else None,
                  models={"embedding": {"name": engine.MODEL, "expected_sha256": engine.EXPECTED},
                          "reranker": {"name": reranker.MODEL, "expected_sha256": reranker.SHA}},
                  gpu_before=engine.gpu(), requests=[])
    processes = []
    try:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            (root / "example.py").write_text(
                "def count_items(items):\n    return len(items)\n", encoding="utf-8")
            (root / "other.py").write_text(
                "def greet():\n    return 'hello'\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            for mode in ("lexical", "semantic", "hybrid", "rerank") * 6:
                meta = {}
                start = time.perf_counter()
                output = server.search(root, "count items length", 4000, meta, mode)
                header = output.splitlines()[0]
                if meta["search"] != mode or " fallback=" in header or meta["errors"]:
                    raise RuntimeError(header)
                if not any(chunk.startswith("example.py:") for chunk in meta["chunks"]):
                    raise RuntimeError("Expected fixture evidence missing: " + mode)
                report["requests"].append(dict(mode=mode, ms=round(
                    (time.perf_counter()-start)*1000, 2), chars=len(output),
                    cached=meta["cached"]))
            if not (server.ENGINE.live() and reranker.RANKER.live()):
                raise RuntimeError("Expected both models running")
            report["gpu_loaded"] = engine.gpu()
            report["working_set_mib"] = {
                "embedding": working_set(server.ENGINE.proc),
                "reranker": working_set(reranker.RANKER.proc)}
            report["warm_latency"] = {}
            for mode in ("lexical", "semantic", "hybrid", "rerank"):
                samples = [r["ms"] for r in report["requests"] if r["mode"] == mode]
                report["warm_latency"][mode] = summarize(samples[1:])
    finally:
        processes = [p for p in (server.ENGINE.proc, reranker.RANKER.proc) if p]
        server.model_control("stop")
        if any(p.poll() is None for p in processes):
            raise RuntimeError("Owned model process still running")
    report["gpu_after_stop"] = engine.gpu()
    before, loaded = report["gpu_before"], report["gpu_loaded"]
    report["sampled_gpu_delta_mib"] = before["free_mib"] - loaded["free_mib"] if before and loaded else None
    report["owned_processes_stopped"] = True
    return report


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
