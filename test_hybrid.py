import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import hybrid
import server


class Fusion(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        for name in ("alpha.py","beta.py","gamma.py","stop-service.cmd"):
            (self.root/name).write_text(("remove port\n" if name.endswith("cmd")
                                        else ("code"+"x"*140+"\n")*60))
        def sources(root,stats):
            stats["mode"]="git"
            return sorted(p.relative_to(root) for p in root.iterdir() if p.is_file())
        def vector(text):
            return ([0,1] if text.startswith("stop-service") else [1,0])+[0]*1022
        for p in (patch.dict(os.environ,ECO_DATA_DIR=str(self.root/"cache")),
                  patch.object(server,"sources",side_effect=sources),
                  patch.object(server.ENGINE,"embed",side_effect=vector)):
            p.start()
            self.addCleanup(p.stop)

    def test_diversity_and_budget(self):
        meta={}
        result=server.search(self.root,"обзор",1000,meta,"hybrid")
        self.assertIn("search=hybrid",result)
        self.assertLessEqual(len(result),1000)
        self.assertEqual(len(set(c.split(":")[0] for c in meta["chunks"][:3])),3)
        self.assertEqual(meta["semantic_blocks"][:5],["alpha.py"]*5)

    def test_bilingual(self):
        meta={}
        server.search(self.root,"Как остановить службу?",4000,meta,"hybrid")
        self.assertEqual(meta["ranked_files"][0],"stop-service.cmd")
        self.assertEqual(meta["semantic_blocks"][-1],"stop-service.cmd")
        self.assertEqual(meta["sparse_order"],["stop-service.cmd"])

    def test_mcp(self):
        args=dict(root=str(self.root),query="stop service",search_mode="hybrid")
        result=server.call("eco_context",args)
        self.assertFalse(result["isError"])
        self.assertIn("search=hybrid",result["content"][0]["text"])

    def test_fallback(self):
        with patch.object(server.ENGINE,"embed",side_effect=RuntimeError()):
            text=server.search(self.root,"service",1000,{},"hybrid")
        self.assertIn("fallback=RuntimeError",text)
        self.assertIn("stop-service.cmd",text)

    def test_exact_beats_alias(self):
        self.assertGreater(hybrid.terms("stop остановить")["stop"],
                           hybrid.terms("остановить")["stop"])
