"""Small file-level retrieval check. Does not launch Android or edit the project."""
import argparse
import json
from pathlib import Path
from time import perf_counter
import server

CASES = [
    ("Где сценарий ожидает окончания загрузки гостевой системы?", "winavd/scripts/start-avd.ps1"),
    ("Каким сценарием завершают эмулятор и снимают пробросы портов?", "winavd/stop-avd.bat"),
    ("Где задают объём оперативной памяти виртуального устройства?", ".android/avd/WinAVD.avd/config.ini"),
]


def run(root):
    print("File-level check, inspect relevant lines separately.")
    for mode in ("lexical","semantic","semantic","hybrid","hybrid"):
        found=0
        for query,want in CASES:
            meta={}
            start=perf_counter()
            text=server.search(root,query,4000,meta,mode)
            paths=list(dict.fromkeys(c.splitlines()[0].rsplit(":",1)[0] for c in meta["chunks"]))
            def pos(items):
                return items.index(want)+1 if want in items else None
            raw=meta.get("semantic_blocks",[])
            distinct=list(dict.fromkeys(raw))
            hit=want in paths[:3]
            found+=int(hit)
            print(json.dumps(dict(mode=mode,expected=want,top3=paths[:3],hit=hit,
                                  semantic_block_rank=pos(raw),semantic_file_rank=pos(distinct),
                                  sparse_rank=pos(meta.get("sparse_order",[])),
                                  before_budget=pos(meta["ranked_files"]),returned_rank=pos(paths),
                                  ms=round((perf_counter()-start)*1000,1),
                                  header=text.splitlines()[0]),ensure_ascii=True))
            if meta["search"]!=mode:
                raise SystemExit("Fallback occurred. Comparison incomplete.")
        print(f"{mode} expected files in top 3: {found}/{len(CASES)}")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    root=parser.parse_args().root.resolve(strict=True)
    if not (root/".git").exists() or not all((root/p).is_file() for _,p in CASES):
        parser.error("Expected WinAVD Git root with all three reference files")
    try:
        run(root)
    finally:
        server.ENGINE.stop()
