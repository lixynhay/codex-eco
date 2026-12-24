import os
import hashlib
import sys
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import subprocess
import engine
import server

FAKE = """
import sys,json,http.server
class Handler(http.server.BaseHTTPRequestHandler):
    def send(self,value):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(value).encode())
    def do_GET(self):
        assert self.path=='/health'
        self.send({'status':'ok'})
    def do_POST(self):
        assert self.path=='/v1/embeddings'
        data=json.loads(self.rfile.read(int(self.headers['content-length'])))
        assert data['input']=='Codex Eco local test'
        self.send({'data':[{'embedding':[0.25]*int(sys.argv[2])}]})
http.server.HTTPServer(('127.0.0.1',int(sys.argv[1])),Handler).serve_forever()
"""


class LocalEngine(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"test model.gguf"
        self.path.write_bytes(b"GGUF")
        self.e=engine.Engine(idle=20,timeout=4)
        self.width=1024
        self.commands=[]
        real=subprocess.Popen
        def fake(args,**kw):
            self.commands.append(args)
            port=args[args.index("--port")+1]
            return real([sys.executable,"-c",FAKE,port,str(self.width)],**kw)
        for obj in [patch.object(engine,"EXPECTED",hashlib.sha256(b"GGUF").hexdigest()),patch.dict(os.environ,ECO_MODEL_PATH=str(self.path)),
                    patch.object(engine,"executable",return_value=sys.executable),
                    patch.object(engine,"gpu",return_value={"free_mib":7311}),
                    patch.object(engine.subprocess,"Popen",side_effect=fake),
                    patch.object(server,"ENGINE",self.e)]:
            obj.start()
            self.addCleanup(obj.stop)
        self.addCleanup(self.e.stop)

    def test_status_no_load(self):
        r=server.call("eco_model_status",{})
        self.assertFalse(json.loads(r["content"][0]["text"])["running"])
        self.assertFalse(self.commands)

    def test_lifecycle(self):
        r=server.call("eco_model_control",{"action":"start"})
        self.assertFalse(r["isError"],r)
        self.assertTrue(self.e.status()["healthy"])
        self.assertEqual(self.e.control("start")["dimensions"],1024)
        self.assertEqual(len(self.commands),1)
        self.assertIn("CUDA0",self.commands[0])
        self.assertIn("127.0.0.1",self.commands[0])
        child=self.e.proc
        self.e.control("stop")
        self.assertIsNotNone(child.poll())

    def test_idle(self):
        self.e.idle=0.15
        self.e.control("start")
        child=self.e.proc
        child.wait(timeout=4)
        self.assertFalse(self.e.status()["running"])

    def test_bad_vector(self):
        self.width=5
        with self.assertRaises(ValueError):
            self.e.control("start")
        self.assertFalse(self.e.live())

    def test_missing_model(self):
        self.path.unlink()
        self.assertTrue(server.call("eco_model_control",{"action":"start"})["isError"])
        self.assertFalse(self.commands)

    def test_low_memory(self):
        with patch.object(engine,"gpu",return_value={"free_mib":800}):
            with self.assertRaises(RuntimeError):
                self.e.control("start")
        self.assertFalse(self.commands)

    def test_nvidia_parse(self):
        result = subprocess.CompletedProcess([], 0, "RTX 4060 Ti, 7311, 8188", "")
        with patch.object(engine.subprocess, "run", return_value=result):
            self.assertEqual(real_gpu()["free_mib"],7311)

    def test_bad_checksum(self):
        self.path.write_bytes(b"GGUF bad")
        with self.assertRaisesRegex(ValueError,"SHA-256"):
            self.e.control("start")
        self.assertFalse(self.commands)

    def test_adjacent(self):
        local = self.path.with_name(engine.MODEL)
        local.write_bytes(b"GGUF")
        with patch.object(engine,"__file__",str(self.path.with_name("engine.py"))):
            self.assertEqual(engine.model_path(),self.path)
            with patch.dict(os.environ,ECO_MODEL_PATH=""):
                # Windows temp paths may use an 8.3 alias; compare file identity.
                self.assertTrue(engine.model_path().samefile(local))
                local.unlink()
                with patch.dict(os.environ,LOCALAPPDATA=str(self.path.parent)):
                    self.assertEqual(engine.model_path(),self.path.parent/"CodexEco"/"models"/engine.MODEL)

    def test_measure(self):
        import benchmark
        with patch.object(benchmark,"gpu",return_value={"free_mib":7311}):
            report=benchmark.measure()
        self.assertEqual(len(report["warm_samples_ms"]),5)
        self.assertEqual(report["dimensions"],1024)
        self.assertEqual(len(self.commands),1)
        self.assertFalse(report["running"])

    def test_direct_launch_timeout_cleanup(self):
        self.e.timeout=0
        with patch.object(engine,"request",return_value={"status":"loading"}), patch.object(
                self.e,"stop",wraps=self.e.stop) as stop:
            with self.assertRaises(TimeoutError):
                self.e.launch()
            self.assertEqual(stop.call_count,2)
        self.assertEqual(len(self.commands),1)
        self.assertIsNone(self.e.proc)
        self.assertIsNone(self.e.port)
        self.assertIsNone(self.e.timer)

    def test_direct_launch_idle(self):
        self.e.launch()
        child=self.e.proc
        self.assertIsNotNone(self.e.timer)
        self.e.launch()
        self.assertIs(self.e.proc,child)
        self.assertEqual(len(self.commands),1)

real_gpu=engine.gpu
