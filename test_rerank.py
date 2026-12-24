import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
import reranker as rr
import server


class Rerank(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        for i in range(10):
            (self.root/f"a{i}.py").write_text(f"def alpha{i}():\n    return {i}")
        self.args=dict(root=str(self.root),query="alpha",search_mode="rerank")
        def sources(root,stats):
            stats["mode"]="git"
            return sorted(p.relative_to(root) for p in root.glob("*.py"))
        self.instance=rr.Ranker()
        self.addCleanup(self.instance.stop)
        for obj in [patch.dict(os.environ,ECO_DATA_DIR=str(self.root/"data")),
                    patch.object(server,"sources",side_effect=sources),
                    patch.object(server.ENGINE,"embed",return_value=[1.0]*1024),
                    patch.object(rr,"RANKER",self.instance)]:
            obj.start()
            self.addCleanup(obj.stop)

    def test_select(self):
        with patch.object(self.instance,"live",return_value=True),patch.object(
                rr,"score",side_effect=lambda port,q,txt:int(txt[1])) as scorer:
            r=server.call("eco_context",self.args)
            text=r["content"][0]["text"]
            self.assertIn("search=rerank",text)
            self.assertEqual(scorer.call_count,8)
            self.assertIn("snippets=4",text)
            self.assertIn("a7.py",text)
            self.assertNotIn("a8.py",text)

    def test_anchor(self):
        c=["b:1-1\nx","a:1-1\ny","d:1-1\nz","e:1-1\nk"]
        rr.anchor(c,"e")
        self.assertTrue(c[0].startswith("b"))
        rr.anchor(c,"a")
        self.assertTrue(c[0].startswith("a"))

    def test_model_error(self):
        with patch.object(self.instance,"launch",side_effect=MemoryError()):
            text=server.call("eco_context",self.args)["content"][0]["text"]
            self.assertIn("search=semantic fallback=rank_MemoryError",text)

    def test_embedding_error(self):
        with patch.object(server.ENGINE,"embed",side_effect=RuntimeError()):
            text=server.call("eco_context",self.args)["content"][0]["text"]
            self.assertIn("search=lexical fallback=RuntimeError",text)

    def test_stops(self):
        with patch.object(self.instance,"stop") as stop,patch.object(server.ENGINE,"control") as ctl:
            server.model_control("stop")
            stop.assert_called_once()
            ctl.assert_called_once_with("stop")

    def test_metadata(self):
        entry=next(rr.named_blocks("demo.py",["class A:","    def f(self): pass"]))
        self.assertIn("Python: A, A.f",entry[3])
        self.assertNotIn("Python:",entry[2])
        self.assertEqual(list(rr.named_blocks("bad.py",["def :"])),list(rr.semantic.blocks("bad.py",["def :"])))

    def test_distinct_cache(self):
        with patch.object(self.instance,"launch",side_effect=RuntimeError()):
            server.call("eco_context",self.args)
            server.call("eco_context",dict(self.args,search_mode="semantic"))
        for folder in ("vectors","vectors_names"):
            self.assertTrue(list((self.root/"data"/folder).glob("*.sqlite3")))

    def test_launch_cleanup(self):
        for fail_ids in (True, False):
            with self.subTest(fail_ids=fail_ids):
                ctx=MagicMock()
                proc=MagicMock()
                ctx.__enter__.return_value=(12345,proc)
                model=self.root/"model.gguf"
                model.touch()
                with patch.object(rr,"model_path",return_value=model), patch.object(
                        rr.engine,"gpu",return_value={"free_mib":4096}), patch.object(
                        rr,"local",return_value=ctx), patch.object(
                        rr,"init_ids",side_effect=ValueError("test") if fail_ids else None), patch.object(
                        rr,"probe",return_value=[{"passed":False}]):
                    with self.assertRaises(ValueError):
                        self.instance.launch()
                ctx.__exit__.assert_called_once_with(None,None,None)
                self.assertIsNone(self.instance.proc)
                self.assertIsNone(self.instance.ctx)
                self.assertIsNone(self.instance.port)

    def test_probe_timeout_stops_launch_and_falls_back(self):
        model=self.root/"model.gguf"
        model.touch()
        ctx=MagicMock()
        ctx.__enter__.return_value=(12345,MagicMock())
        with patch.object(rr,"model_path",return_value=model), patch.object(
                rr.engine,"gpu",return_value={"free_mib":4096}), patch.object(
                rr,"local",return_value=ctx), patch.object(rr,"init_ids"), patch.object(
                rr,"score",side_effect=TimeoutError()) as scorer:
            text=server.call("eco_context",self.args)["content"][0]["text"]
        scorer.assert_called_once()
        ctx.__exit__.assert_called_once_with(None,None,None)
        self.assertIsNone(self.instance.proc)
        self.assertIn("search=semantic fallback=rank_TimeoutError",text)

    def test_standalone_probe_collects_timeout_diagnostics(self):
        with patch.object(rr,"score",side_effect=TimeoutError("timeout")):
            checks=rr.probe(12345)
        self.assertEqual(len(checks),4)
        for check in checks:
            self.assertFalse(check["passed"])
            self.assertEqual(check["attempts"],[{"error":"timeout"}]*4)
