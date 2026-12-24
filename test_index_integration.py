import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import server
import candidate_index

class IndexIntegration(unittest.TestCase):
    def test_worktree_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            subprocess.run(["git","init","-q",str(root)],check=True)
            p=root/"sample.py"
            p.write_text("value = 'alpha'\n",encoding="utf-8")
            subprocess.run(["git","-C",str(root),"add","."],check=True)
            def rank(root,docs,query,engine,stats):
                return [(0,0,d[0],d[1],d[2]) for d in docs]
            def search():
                meta={}
                result=server.search(root,"value",4000,meta,"semantic")
                self.assertEqual(meta["errors"],0)
                return result,meta
            candidate_index.CACHE.clear()
            self.addCleanup(candidate_index.CACHE.clear)
            with patch("server.semantic.rank",side_effect=rank):
                first,m=search()
                self.assertIn("alpha",first)
                self.assertEqual(m["index_misses"],1)
                self.assertEqual(search()[1]["index_hits"],1)
                st=p.stat()
                p.write_text("value = 'bravo'\n",encoding="utf-8")
                os.utime(p,ns=(st.st_atime_ns,st.st_mtime_ns))
                edited,m=search()
                self.assertIn("bravo",edited)
                self.assertNotIn("alpha",edited)
                self.assertEqual(m["index_misses"],1)
                subprocess.run(["git","-C",str(root),"mv","sample.py","renamed.py"],check=True)
                renamed,m=search()
                self.assertIn("renamed.py",renamed)
                self.assertNotIn("sample.py",renamed)
                (root/"renamed.py").unlink()
                deleted,m=search()
                self.assertNotIn("bravo",deleted)
                self.assertEqual(m["files"],0)
