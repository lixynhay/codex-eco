import unittest
from unittest.mock import patch
import token_session

class TokenSession(unittest.TestCase):
    def test_totals(self):
        def search(root,prompt,budget,meta,mode):
            meta.update(search="lexical",errors=0,limited=False,cached=0)
            return "fallback=capacity private"
        with patch("token_session.server.search",side_effect=search), patch("token_session.baseline",return_value=(["a"*100],{})), patch("token_session.count",side_effect=len), patch("token_session.server.model_control") as stop:
            result=token_session.run(".","hello",2,12000)
        self.assertEqual(result["baseline_total"],105)
        self.assertEqual(len(result["requests"]),2)
        self.assertEqual(result["requests"][0]["eco_total"],30)
        self.assertNotIn("private",str(result))
        stop.assert_called_once_with("stop")

    def test_cleanup(self):
        with patch("token_session.server.search",side_effect=RuntimeError), patch("token_session.server.model_control") as stop:
            with self.assertRaises(RuntimeError):
                token_session.run(".","hello",1,12000)
        stop.assert_called_once_with("stop")
