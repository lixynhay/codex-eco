import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
import content_guard
import server

class ContentGuard(unittest.TestCase):
    def test_patterns(self):
        for text,secret in [
            ('api_key = "synthetic-value"','synthetic-value'),
            ('"password": "example-value"','example-value'),
            ('url = "https://demo:fakepass@example.invalid"','fakepass'),
            ('Authorization: Bearer synthetic123456789','synthetic123456789'),
            ('-----BEGIN PRIVATE KEY-----\nsynthetic\n-----END PRIVATE KEY-----','synthetic')]:
            clean=content_guard.redact(text)
            self.assertNotIn(secret,clean)
            self.assertEqual(clean.count("\n"),text.count("\n"))
    def test_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"settings.py").write_text('api_key = "synthetic-value"\n',encoding="utf-8")
            def sources(root,stats):
                stats["mode"]="git"
                return [Path("settings.py")]
            def rank(root,docs,query,engine,stats):
                self.assertNotIn("synthetic-value",str(docs))
                return [(0,0,d[0],d[1],d[2]) for d in docs]
            with patch("server.sources",side_effect=sources),patch("server.semantic.rank",side_effect=rank):
                for mode in ("lexical","semantic"):
                    meta={}
                    result=server.search(root,"api_key",4000,meta,mode)
                    self.assertNotIn("synthetic-value",result)
                    self.assertIn("[REDACTED]",result)
                    self.assertEqual(meta["redacted_files"],1)
