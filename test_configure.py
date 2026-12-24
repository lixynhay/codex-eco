import json
import tempfile
import unittest
from pathlib import Path
from configure import configure

class Configure(unittest.TestCase):
    def test_preserve(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            p=root/".mcp.json"
            p.write_text(json.dumps({"other":1,"mcpServers":{"external":{"command":"test"},"eco":{"env":{"A":"B"}}}}))
            configure(root)
            data=json.loads(p.read_text())
            self.assertEqual(data["other"],1)
            self.assertEqual(data["mcpServers"]["external"],{"command":"test"})
            self.assertEqual(data["mcpServers"]["eco"]["env"],{"A":"B"})
    def test_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/".mcp.json"
            p.write_text("{invalid")
            with self.assertRaises(ValueError):
                configure(tmp)
            self.assertEqual(p.read_text(),"{invalid")
