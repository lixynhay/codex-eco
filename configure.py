import pathlib,json,sys
p=pathlib.Path(__file__).resolve().parent
(p/'.mcp.json').write_text(json.dumps({'mcpServers':{'eco':{'command':sys.executable,'args':[str(p/'server.py')]}}},indent=2),encoding='utf-8')
