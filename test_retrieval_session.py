import unittest
from unittest.mock import patch
import retrieval_session


class RetrievalSession(unittest.TestCase):
    def test_repeats(self):
        def search(root, prompt, budget, meta, mode):
            meta.update(search="lexical", cached=0, chunks=["private"], errors=0, limited=False)
            return "search=lexical fallback=capacity\nprivate"
        with patch("retrieval_session.server.search", side_effect=search) as call, patch("retrieval_session.server.model_control") as stop:
            result = retrieval_session.run(".", ["private"], ["rerank"], 3, 12000)
        self.assertEqual(call.call_count, 3)
        self.assertTrue(all(r["fallback"] for r in result["requests"]))
        self.assertNotIn("private", str(result))
        stop.assert_called_once_with("stop")

    def test_cleanup_on_error(self):
        with patch("retrieval_session.server.search", side_effect=RuntimeError), patch("retrieval_session.server.model_control") as stop:
            with self.assertRaises(RuntimeError):
                retrieval_session.run(".", ["query"], ["rerank"], 1, 12000)
        stop.assert_called_once_with("stop")
