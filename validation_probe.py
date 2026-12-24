"""Opt-in local hardware smoke test using only a synthetic Git fixture."""
import json
import subprocess
import tempfile
import time
from pathlib import Path

import engine
import reranker
import server


def run():
    report = {"gpu_before": engine.gpu(), "requests": []}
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
            for mode in ("lexical", "semantic", "hybrid", "rerank", "rerank"):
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
    finally:
        processes = [p for p in (server.ENGINE.proc, reranker.RANKER.proc) if p]
        server.model_control("stop")
        if any(p.poll() is None for p in processes):
            raise RuntimeError("Owned model process still running")
    report["gpu_after_stop"] = engine.gpu()
    report["owned_processes_stopped"] = True
    return report


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
