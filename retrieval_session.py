"""Local retrieval benchmark; no Codex calls, no prompt or source in report."""
import argparse
import json
import time
from pathlib import Path
import server


def run(root, prompts, modes, repeats, max_chars):
    rows = []
    try:
        for i, prompt in enumerate(prompts):
            for mode in modes:
                for repeat in range(repeats):
                    meta = {}
                    start = time.perf_counter()
                    output = server.search(root, prompt, max_chars, meta, mode)
                    ms = round((time.perf_counter()-start)*1000, 2)
                    header = output.splitlines()[0]
                    rows.append(dict(prompt_id=i+1, repeat=repeat+1,
                                     requested_mode=mode, actual_mode=meta["search"],
                                     fallback=" fallback=" in header,
                                     ms=ms, chars=len(output), cached=meta["cached"],
                                     blocks_seen=meta.get("blocks_seen"),
                index_hits=meta.get("index_hits",0),
                index_misses=meta.get("index_misses",0),
                explicit_matched=meta.get("explicit_matched",0),
                explicit_candidate_files=meta.get("explicit_candidate_files",0),
                explicit_output_files=meta.get("explicit_output_files",0),
                explicit_missing_files=meta.get("explicit_missing_files",0),
                                     prefiltered=meta.get("prefiltered"),
                                     snippets=len(meta["chunks"]), errors=meta["errors"],
                                     limited=meta["limited"],
                                     timings_ms={k:round(v,2) for k,v in meta.get("timings_ms",{}).items()}))
    finally:
        server.model_control("stop")
    return dict(schema_version=1, quality_verified=False, requests=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--prompt-file", required=True, type=Path, action="append")
    parser.add_argument("--mode", choices=("lexical","semantic","hybrid","rerank"),
                        action="append")
    parser.add_argument("--repeats", type=int, default=3, choices=range(1,21))
    parser.add_argument("--max-chars", type=int, default=12000)
    args = parser.parse_args()
    prompts = [p.read_text(encoding="utf-8-sig") for p in args.prompt_file]
    print(json.dumps(run(args.root, prompts, args.mode or ["rerank"],
                         args.repeats, args.max_chars), indent=2))


if __name__ == "__main__":
    main()
