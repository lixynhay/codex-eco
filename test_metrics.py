import os, unittest, tempfile, subprocess, sys, json
from pathlib import Path
from unittest.mock import patch
import server
from telemetry import Meter


class Metrics(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.data=self.root/"data"
        self.project=self.root/"project"
        self.project.mkdir()
        env=patch.dict(os.environ,ECO_DATA_DIR=str(self.data),ECO_TELEMETRY="1")
        env.start()
        self.addCleanup(env.stop)
        swap=patch.object(server,"meter",Meter())
        swap.start()
        self.addCleanup(swap.stop)
        for i in range(10):
            (self.project/f"check{i}.ps1").write_text("needle_sample "+"x"*180,encoding="utf-8")
        self.args=dict(root=str(self.project),query="needle_sample query_unique")

    def run_tool(self,name,**args):
        result=server.call(name,args)
        self.assertFalse(result["isError"],result)
        text=result["content"][0]["text"]
        return text if name=="eco_context" else json.loads(text)

    def test_duplicates(self):
        a=self.run_tool("eco_context",**self.args)
        b=self.run_tool("eco_context",**self.args)
        stats=self.run_tool("eco_stats")
        self.assertEqual(stats["chars"],len(a)+len(b))
        self.assertEqual(stats["repeated"],10)
        self.assertEqual(stats["calls"],2)
        self.assertEqual(len(self.run_tool("eco_history")),2)
        self.assertEqual(self.run_tool("eco_stats"),stats)

    def test_history_and_compare(self):
        self.run_tool("eco_context",**self.args)
        server.meter=Meter()
        self.run_tool("eco_context",**self.args,max_chars=1000)
        new,old=self.run_tool("eco_history")
        self.assertNotEqual(new["session"],old["session"])
        self.assertEqual(new["repeated"],0)
        report=self.run_tool("eco_benchmark",baseline=old["id"],candidate=new["id"])
        self.assertLess(report["chars_change_pct"],0)
        cmd=[sys.executable,str(Path(__file__).with_name("report.py")),"--compare","1","2"]
        self.assertEqual(json.loads(subprocess.check_output(cmd)),report)

    def test_privacy(self):
        self.run_tool("eco_context",**self.args)
        raw=(self.data/"telemetry.sqlite3").read_bytes()
        for value in (b"needle_sample",b"query_unique",b"check0.ps1",str(self.project).encode()):
            self.assertNotIn(value,raw)

    def test_unavailable_storage(self):
        self.data.write_text("unavailable")
        self.assertIn("needle_sample",self.run_tool("eco_context",**self.args))
        self.assertEqual(self.run_tool("eco_stats")["unsaved"],1)

    def test_off(self):
        with patch.dict(os.environ,ECO_TELEMETRY="0"):
            server.meter=Meter()
            self.run_tool("eco_context",**self.args)
            self.assertFalse(self.run_tool("eco_stats")["enabled"])
            self.assertFalse(self.data.exists())

    def test_errors(self):
        self.assertTrue(server.call("eco_context",dict(self.args,max_chars=1))["isError"])
        self.run_tool("eco_context",**self.args)
        self.assertEqual(self.run_tool("eco_stats")["failed"],1)
        self.assertTrue(server.call("eco_benchmark",dict(baseline=1,candidate=2))["isError"])

    def test_stdio(self):
        messages=[("initialize",{}),("tools/list",{})]
        for name,args in [("eco_context",self.args),("eco_context",self.args),
                          ("eco_stats",{}),("eco_history",{}),
                          ("eco_benchmark",dict(baseline=1,candidate=2))]:
            messages.append(("tools/call",dict(name=name,arguments=args)))
        payload="".join(json.dumps(dict(jsonrpc="2.0",id=i,method=m,params=p))+"\n"
                        for i,(m,p) in enumerate(messages))
        responses=subprocess.check_output([sys.executable,server.__file__],input=payload.encode())
        results=[json.loads(line)["result"] for line in responses.splitlines()]
        self.assertEqual(results[0]["serverInfo"]["version"],"0.3.1")
        self.assertEqual(len(results[1]["tools"]),6)
        self.assertEqual(len(results),7)
        self.assertFalse(any(r["isError"] for r in results[2:]))

if __name__=="__main__":
    unittest.main()
