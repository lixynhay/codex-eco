"""One optional, process-owned llama-server per Eco MCP server."""
import atexit
import audit_debug
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import socket
import subprocess
import threading
import time

HOST = "127.0.0.1"
MODEL = "Qwen3-Embedding-0.6B-Q8_0.gguf"
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def executable(name):
    if name == "llama-server" and os.getenv("ECO_LLAMA_SERVER"):
        p = Path(os.environ["ECO_LLAMA_SERVER"])
        return str(p) if p.is_absolute() and p.is_file() else None
    # Avoid implicit current-directory lookup on Windows.
    filename = name + (".exe" if os.name == "nt" else "")
    for entry in os.get_exec_path():
        folder = Path(entry.strip('"'))
        if folder.is_absolute():
            p = folder / filename
            if p.is_file() and os.access(p, os.X_OK):
                return str(p)
    return None


EXPECTED = "06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439"


def verify(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024*1024), b""):
            digest.update(block)
    if digest.hexdigest() != EXPECTED:
        raise ValueError("SHA-256 mismatch for official Qwen Q8_0. Launch cancelled.")
    return digest.hexdigest()


def model_path():
    if os.getenv("ECO_MODEL_PATH"):
        return Path(os.environ["ECO_MODEL_PATH"])
    adjacent = Path(__file__).resolve().with_name(MODEL)
    if adjacent.is_file():
        return adjacent
    base = Path(os.getenv("LOCALAPPDATA") or Path.home())/"CodexEco"/"models"
    return base/MODEL


def gpu():
    smi = executable("nvidia-smi")
    if not smi:
        return None
    try:
        data = subprocess.check_output(
            [smi, "-i", "0", "--query-gpu=name,memory.free,memory.total",
             "--format=csv,noheader,nounits"], timeout=4, stderr=subprocess.DEVNULL,
            creationflags=FLAGS, text=True)
        name, free, total = data.strip().rsplit(",", 2)
        return dict(name=name, free_mib=int(free), total_mib=int(total))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def request(port, route, payload=None):
    conn = http.client.HTTPConnection(HOST, port, timeout=1 if payload is None else 10)
    try:
        conn.request("GET" if payload is None else "POST", route,
                     None if payload is None else json.dumps(payload),
                     {"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise OSError("llama HTTP %s" % response.status)
        return json.loads(response.read(131072))
    finally:
        conn.close()


class Engine:
    def __init__(self, idle=300, timeout=45):
        self.lock = threading.RLock()
        self.idle, self.timeout = idle, timeout
        self.proc = self.timer = self.port = None
        self.deadline = 0

    def live(self):
        return self.proc is not None and self.proc.poll() is None

    def status(self):
        with self.lock:
            alive = self.live()
            ready = False
            if alive:
                try:
                    ready = request(self.port, "/health").get("status") == "ok"
                except (OSError, ValueError, AttributeError, http.client.HTTPException):
                    pass
            p = model_path()
            return dict(server_found=bool(executable("llama-server")), gpu=gpu(),
                        model_path=str(p), model_present=p.is_absolute() and p.is_file(),
                        running=alive, healthy=ready, port=self.port if alive else None,
                        idle_seconds_left=max(0, round(self.deadline-time.monotonic())) if alive else 0)

    def stop(self):
        with self.lock:
            if self.timer:
                self.timer.cancel()
                self.timer = None
            if self.live():
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=3)
            self.proc = self.port = None
            return {"running": False}

    def expire(self):
        with self.lock:
            if not self.live():
                return
            remaining = self.deadline - time.monotonic()
            if remaining > 0:
                # The Windows timer can fire before the monotonic deadline.
                self.schedule_expiry(remaining)
                return
            self.stop()

    def schedule_expiry(self, delay):
        if self.timer:
            self.timer.cancel()
        self.timer = threading.Timer(delay, self.expire)
        self.timer.daemon = True
        self.timer.start()

    def arm(self):
        self.deadline = time.monotonic()+self.idle
        self.schedule_expiry(self.idle)

    def launch(self):
        with self.lock:
            if self.live():
                self.arm()
                return
            self.stop()
            try:
                self._launch()
                self.arm()
            except BaseException:
                self.stop()
                raise

    def _launch(self):
        exe = executable("llama-server")
        if not exe:
            raise RuntimeError("Set ECO_LLAMA_SERVER to the absolute llama-server executable")
        p = model_path()
        if not p.is_absolute() or p.suffix.lower() != ".gguf" or not p.is_file():
            raise RuntimeError("Missing local model. Set ECO_MODEL_PATH to an absolute GGUF file")
        with p.open("rb") as f:
            if f.read(4) != b"GGUF":
                raise ValueError("Invalid GGUF header")
        audit_debug.phase("embedding_verify")
        verify(p)
        card = gpu()
        audit_debug.phase("embedding_gpu", free_mib=card["free_mib"] if card else None)
        if not card or card["free_mib"] < 1536:
            raise RuntimeError("Need GPU 0 with at least 1536 MiB free according to nvidia-smi")
        with socket.socket() as sock:
            sock.bind((HOST,0))
            self.port = sock.getsockname()[1]
        args = [exe, "-m", str(p), "--host", HOST, "--port", str(self.port),
                "--embedding", "--pooling", "last", "--device", "CUDA0",
                "-ngl", "99", "-c", "4096", "-np", "1"]
        audit_debug.phase("embedding_spawn")
        self.proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, creationflags=FLAGS)
        end = time.monotonic()+self.timeout
        while self.live():
            try:
                if request(self.port, "/health").get("status") == "ok":
                    audit_debug.phase("embedding_ready")
                    return
            except (OSError, ValueError, http.client.HTTPException):
                pass
            if time.monotonic() >= end:
                raise TimeoutError("llama-server startup timeout")
            time.sleep(0.15)
        raise RuntimeError(f"llama-server exited ({self.proc.returncode}). Check build flags and GGUF")

    def embed(self, text):
        with self.lock:
            try:
                if not self.live():
                    self.launch()
                reply = request(self.port, "/v1/embeddings", {"input":text,"model":"local"})
                vec = reply["data"][0]["embedding"]
                if (not self.live() or not isinstance(vec,list) or len(vec)!=1024
                        or not all(math.isfinite(x) for x in vec) or not any(vec)):
                    raise ValueError("Expected a finite nonzero 1024-dimensional vector")
                self.arm()
                return vec
            except Exception:
                self.stop()
                raise

    def control(self, action):
        if action == "stop":
            return self.stop()
        if action != "start":
            raise ValueError("Expected start or stop")
        vec = self.embed("Codex Eco local test")
        return dict(running=True, port=self.port, dimensions=len(vec), idle_seconds=self.idle)


ENGINE = Engine()
atexit.register(ENGINE.stop)

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test", action="store_true", help="Run a local embedding and unload")
    parser.add_argument("--verify", action="store_true", help="Check official Q8_0 SHA-256")
    options = parser.parse_args()
    if options.verify:
        print(json.dumps({"sha256":verify(model_path())}))
    print(json.dumps(ENGINE.status()))
    if options.test:
        try:
            print(json.dumps(ENGINE.control("start")))
            print(json.dumps(ENGINE.status()))
        finally:
            print(json.dumps(ENGINE.stop()))
