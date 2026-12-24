"""Compare hypothetical eligible-file context with Eco using local Qwen tokenizer."""
import argparse
import json
import time
from pathlib import Path
import itertools
import server
import reranker


def baseline(root):
    root=Path(root).resolve(strict=True)
    stats=dict(entries=0,errors=0,limited=False)
    files=[]
    size=0
    for i,rel in enumerate(server.sources(root,stats)):
        if i>=20000 or len(files)>=1500 or size>=16000000:
            stats["limited"]=True
            break
        if not server.eligible(rel):
            continue
        p=root/rel
        try:
            if any(server.linked(q) for q in itertools.takewhile(lambda q:q!=root,[p,*p.parents])):
                continue
            if not p.resolve().is_relative_to(root) or not p.is_file() or p.stat().st_size>250000:
                continue
            data=p.read_bytes()
            size+=len(data)
            text=data.decode("utf-16" if data.startswith((b"\xff\xfe",b"\xfe\xff")) else "utf-8-sig")
            if "\0" not in text:
                files.append(rel.as_posix()+"\n"+text)
        except (OSError,UnicodeError,RuntimeError):
            stats["errors"]+=1
    return files,stats


def count(text):
    ranker=reranker.RANKER
    with ranker.lock:
        if not ranker.live():
            ranker.launch()
        total=0
        for start in range(0,len(text),4000):
            tokens=reranker.post(ranker.port,"/tokenize",dict(content=text[start:start+4000],add_special=False,parse_special=False))["tokens"]
            total+=len(tokens)
        ranker.deadline=time.monotonic()+ranker.idle
        ranker.schedule()
        return total


def run(root,prompt,repeats,max_chars,show_context=False):
    rows=[]
    try:
        # Measure first retrieval before tokenizer startup or baseline tokenization.
        for i in range(repeats):
            meta={}
            start=time.perf_counter()
            output=server.search(root,prompt,max_chars,meta,"rerank")
            elapsed=(time.perf_counter()-start)*1000
            rows.append(dict(repeat=i+1,search_ms=round(elapsed,2),
                actual_mode=meta["search"],fallback=" fallback=" in output.splitlines()[0],
                errors=meta["errors"],limited=meta["limited"],cached=meta["cached"],
                blocks_seen=meta.get("blocks_seen"),
                index_hits=meta.get("index_hits",0),
                index_misses=meta.get("index_misses",0),
                explicit_matched=meta.get("explicit_matched",0),
                explicit_candidate_files=meta.get("explicit_candidate_files",0),
                explicit_output_files=meta.get("explicit_output_files",0),
                explicit_missing_files=meta.get("explicit_missing_files",0),chars=len(output),
                timings_ms={k:round(v,2) for k,v in meta.get("timings_ms",{}).items()},
                _output=output))
        start=time.perf_counter()
        files,scan=baseline(root)
        prompt_tokens=count(prompt)
        baseline_tokens=sum(count(f) for f in files)
        for row in rows:
            output=row.pop("_output")
            row["eco_context_tokens"]=count(output)
            row["eco_total"]=prompt_tokens+row["eco_context_tokens"]
            total=prompt_tokens+baseline_tokens
            row["saved_tokens"]=total-row["eco_total"]
            row["savings_pct"]=round(100*row["saved_tokens"]/total,2) if total else None
            if show_context:
                row["context"]=output
        return dict(schema_version=1,tokenizer="Qwen3 reranker proxy, not Codex",
            baseline_kind="hypothetical eligible-file context",chunked_tokenization=True,
            baseline_files=len(files),baseline_scan=scan,prompt_tokens=prompt_tokens,
            baseline_context_tokens=baseline_tokens,baseline_total=prompt_tokens+baseline_tokens,
            tokenization_and_baseline_ms=round((time.perf_counter()-start)*1000,2),
            quality_verified=False,requests=rows)
    finally:
        server.model_control("stop")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",required=True,type=Path)
    p.add_argument("--prompt-file",required=True,type=Path)
    p.add_argument("--repeats",type=int,choices=range(1,21),default=5)
    p.add_argument("--max-chars",type=int,default=12000)
    p.add_argument("--show-context",action="store_true")
    a=p.parse_args()
    print(json.dumps(run(a.root,a.prompt_file.read_text(encoding="utf-8-sig"),a.repeats,a.max_chars,a.show_context),indent=2,ensure_ascii=True))


if __name__=="__main__":
    main()
