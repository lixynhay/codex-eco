import json
import os
import pathlib
import sys
import tempfile

def configure(root):
    root=pathlib.Path(root).resolve()
    target=root/".mcp.json"
    if target.is_symlink():
        raise ValueError("Refusing symlink configuration")
    config=json.loads(target.read_text(encoding="utf-8-sig")) if target.exists() else {}
    if not isinstance(config,dict):
        raise ValueError("Expected configuration object")
    servers=config.setdefault("mcpServers",{})
    if not isinstance(servers,dict):
        raise ValueError("Expected mcpServers object")
    eco=servers.setdefault("eco",{})
    if not isinstance(eco,dict):
        raise ValueError("Expected eco configuration object")
    eco.update(command=sys.executable,args=[str(root/"server.py")])
    fd,name=tempfile.mkstemp(prefix=".mcp-",suffix=".tmp",dir=root)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as stream:
            json.dump(config,stream,indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name,target)
    finally:
        pathlib.Path(name).unlink(missing_ok=True)

if __name__=="__main__":
    configure(pathlib.Path(__file__).resolve().parent)
