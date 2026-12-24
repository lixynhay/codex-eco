import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
import semantic
import server


@unittest.skipUnless(shutil.which("git"),"Git required")
class Semantic(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.a=self.root/"a.ps1"
        self.b=self.root/"b.ps1"
        self.a.write_text("Write-Output normal")
        self.b.write_text("WaitForBoot old")
        subprocess.check_call(["git","init","-q",str(self.root)])
        subprocess.check_call(["git","-C",str(self.root),"add","a.ps1","b.ps1"])
        (self.root/"private.ps1").write_text("private_sample")
        env=patch.dict(os.environ,ECO_DATA_DIR=str(self.root/"db"))
        env.start()
        self.addCleanup(env.stop)
        def vector(text):
            return ([1,0] if "WaitForBoot" in text or "Query:" in text else [0,1])+[0]*1022
        mock=patch.object(server.ENGINE,"embed",side_effect=vector)
        self.embed=mock.start()
        self.addCleanup(mock.stop)

    def query(self,q="ожидание загрузки",mode="semantic"):
        args=dict(root=str(self.root),query=q,max_chars=1000,search_mode=mode)
        result=server.call("eco_context",args)
        self.assertFalse(result["isError"],result)
        text=result["content"][0]["text"]
        self.assertLessEqual(len(text),1000)
        self.assertIn(f"chars={len(text):05}",text)
        return text

    def test_ranking_cache_and_privacy(self):
        result=self.query()
        self.assertIn("search=semantic cached=0/2",result)
        self.assertTrue(result.splitlines()[1].startswith("b.ps1"))
        self.assertIn("cached=2/2",self.query())
        self.assertEqual(self.embed.call_count,4)
        self.assertNotIn("private_sample",str(self.embed.call_args_list))
        data=next((self.root/"db"/"vectors").glob("*.sqlite3")).read_bytes()
        for word in ("WaitForBoot","b.ps1","загрузки"):
            self.assertNotIn(word.encode(),data)

    def test_refresh(self):
        self.query()
        self.b.write_text("WaitForBoot changed")
        text=self.query()
        self.assertIn("cached=1/2",text)
        self.assertNotIn("old",text)
        self.b.unlink()
        self.assertNotIn("WaitForBoot",self.query())

    def test_failure(self):
        self.embed.side_effect=RuntimeError("test")
        text=self.query("WaitForBoot")
        self.assertIn("search=lexical fallback=RuntimeError",text)
        self.assertIn("WaitForBoot old",text)

    def test_lexical(self):
        self.query("WaitForBoot","lexical")
        self.embed.assert_not_called()

    def test_capacity(self):
        with patch.object(semantic,"LIMIT",1):
            result=self.query("WaitForBoot")
            self.assertIn("search=semantic cached=0/1 candidates=1/2",result)
            self.assertIn("b.ps1",result)
            self.assertNotIn("fallback=",result)
        self.assertEqual(self.embed.call_count,2)

    def test_no_git(self):
        with patch.object(server,"sources",side_effect=self.folder):
            self.assertIn("fallback=git_required",self.query())
        self.embed.assert_not_called()

    def folder(self,root,stats):
        stats["mode"]="folder"
        return [Path("a.ps1")]

    def test_cache_error(self):
        with patch.object(semantic,"cache",side_effect=OSError()):
            self.assertIn("fallback=OSError",self.query("WaitForBoot"))
        self.embed.assert_not_called()

    def test_corrupt_cache(self):
        self.query()
        path=next((self.root/"db"/"vectors").glob("*.sqlite3"))
        damaged=b"not a sqlite database"
        path.write_bytes(damaged)
        meta={}
        result=server.search(self.root,"WaitForBoot",4000,meta,"semantic")
        self.assertIn("search=semantic",result)
        self.assertNotIn("fallback=",result)
        self.assertTrue(meta["cache_degraded"])
        self.assertEqual(path.read_bytes(),damaged)

    def test_budget_after_embedding(self):
        with patch.object(semantic.time,"monotonic",side_effect=[0,0,26]):
            with self.assertRaises(TimeoutError):
                semantic.rank(self.root,[], "sample",server.ENGINE,{"cached":0})

    def test_budget_shared_on_corruption(self):
        import sqlite3
        error=sqlite3.DatabaseError("test")
        error.sqlite_errorcode=sqlite3.SQLITE_NOTADB
        with patch.object(semantic,"cache",side_effect=error), patch.object(
                semantic.time,"monotonic",side_effect=[0,26]):
            with self.assertRaises(TimeoutError):
                semantic.rank(self.root,[], "sample",server.ENGINE,{"cached":0})
        self.embed.assert_not_called()
