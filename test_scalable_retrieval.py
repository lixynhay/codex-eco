import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import server


class ScalableRetrieval(unittest.TestCase):
    def test_formats(self):
        for name in ("index.html", "en/styles.css", "sitemap.xml", "Dockerfile",
                     "deploy/nginx/site.conf", "compose.yaml", ".github/workflows/ci.yml",
                     "package.json"):
            self.assertTrue(server.eligible(Path(name)), name)
        for name in (".env", ".github/private.yml", ".github/workflows/secret.yml",
                     "credentials/config.json", "node_modules/package.json",
                     ".git/config", "private.key"):
            self.assertFalse(server.eligible(Path(name)), name)

    def test_capacity_keeps_relevant_late_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"a.py").write_text("ordinary line\n"*5200, encoding="utf-8")
            (root/"z.py").write_text("unique_target\n", encoding="utf-8")
            def sources(root, stats):
                stats["mode"]="git"
                return [Path("a.py"), Path("z.py")]
            def rank(root, docs, query, engine, stats):
                self.assertEqual(len(docs), 512)
                self.assertTrue(any(d[0]=="z.py" for d in docs))
                return [(0,0,d[0],d[1],d[2]) for d in docs if d[0]=="z.py"]
            with patch("server.sources", side_effect=sources), patch("server.semantic.rank", side_effect=rank):
                meta={}
                result=server.search(root,"unique_target",12000,meta,"semantic")
            self.assertIn("search=semantic",result)
            self.assertIn("candidates=512/521",result)
            self.assertNotIn("fallback=",result)
            self.assertIn("z.py",result)

    def test_explicit_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            names=[f"unit{i}.py" for i in range(6)]
            for name in names:
                (root/name).write_text("value = 1\n",encoding="utf-8")
            def sources(root,stats):
                stats["mode"]="git"
                return list(map(Path,names))
            def rank(root,docs,query,engine,stats):
                return [(i,0,d[0],d[1],d[2]) for i,d in enumerate(docs)]
            with patch("server.sources",side_effect=sources), patch("server.semantic.rank",side_effect=rank), patch("server.reranker.RANKER.order",side_effect=lambda ranked,docs,query: ranked[:1]):
                meta={}
                result=server.search(root,"Review "+" ".join(names)+" detail"*300,12000,meta,"rerank")
            self.assertEqual(meta["explicit_candidate_files"],6)
            self.assertEqual(meta["explicit_output_files"],6)
            self.assertEqual(meta["explicit_missing_files"],0)
            self.assertLessEqual(len(result),12000)
