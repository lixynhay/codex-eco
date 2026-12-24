import audit_debug
import hashlib
import content_guard
import candidate_index
import query_plan
import reranker
import hybrid
import semantic
from engine import ENGINE
from telemetry import Meter, VERSION
from time import perf_counter
import json, sys, pathlib, subprocess, re
import os, stat, itertools, collections, heapq, shutil

EXT = set(".py .ts .tsx .js .jsx .go .rs .java .cs .cpp .c .h .rb .php .vue .svelte .ps1 .psm1 .bat .cmd .sh .kt .kts .gradle .md .html .htm .css .scss .xml .yaml .yml .json .toml .conf .sql .rst .mdx".split())
SKIP = set("vendor node_modules secrets credentials build dist snapshots system-images cache __pycache__".split())

def eligible(rel):
    parts = rel.parts
    if not parts or rel.is_absolute() or rel.drive or '..' in parts:
        return False
    if tuple(x.lower() for x in parts[:2]) == ('.android', 'avd'):
        return len(parts)==4 and parts[2].lower().endswith('.avd') and parts[3].lower()=='config.ini'
    workflow = len(parts)==3 and parts[:2]==('.github','workflows') and rel.suffix.lower() in ('.yml','.yaml')
    if any((x.startswith('.') and not (workflow and i==0)) or x.lower() in SKIP for i,x in enumerate(parts)):
        return False
    if re.search(r'password|credential|secret|private.key|access.token', rel.as_posix(), re.I):
        return False
    return rel.suffix.lower() in EXT or rel.name.lower() in ('source.properties','config.ini','dockerfile','makefile','robots.txt') or rel.name.lower().startswith('dockerfile.')

def linked(p):
    s = p.lstat()
    return stat.S_ISLNK(s.st_mode) or bool(getattr(s,'st_file_attributes',0) & 1024)

def walk(root, stats):
    queue = collections.deque([root])
    while queue:
        folder = queue.popleft()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    stats['entries'] += 1
                    if stats['entries'] > 20000:
                        stats['limited'] = True
                        return
                    p = pathlib.Path(entry.path)
                    rel = p.relative_to(root)
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name.lower() in SKIP or linked(p):
                            continue
                        if rel.parts[0].lower()=='.android':
                            if len(rel.parts)>3 or (len(rel.parts)>1 and rel.parts[1].lower()!='avd'):
                                continue
                        elif entry.name.startswith('.') and rel.parts!=('.github',):
                            continue
                        if len(rel.parts)<10:
                            queue.append(p)
                    elif entry.is_file(follow_symlinks=False):
                        yield rel
        except OSError:
            stats['errors'] += 1

def sources(root, stats):
    marker = False
    for p in (root,*root.parents):
        if os.path.lexists(p/'.git'):
            marker = True
            break
        if p.is_mount():
            break
    git = shutil.which('git')
    if git:
        proc = subprocess.run([git,'-C',str(root),'ls-files','-z','--cached'],capture_output=True,timeout=15,env=dict(os.environ,LC_ALL="C",LANGUAGE="C"))
        if proc.returncode==0:
            stats['mode']='git'
            for name in proc.stdout.split(b'\0'):
                if name:
                    yield pathlib.Path(os.fsdecode(name))
            return
        if os.path.lexists(root/'.git') or b'not a git repository' not in proc.stderr.lower():
            raise ValueError('Git enumeration failed. Check repository access.')
    elif marker:
        raise ValueError('Install Git to search tracked files.')
    stats['mode']='folder'
    yield from walk(root, stats)

def line_matches(name, lines, terms):
    lower_name = name.casefold()
    path_score = sum(t in lower_name for t in terms)

    def matches():
        for i, line in enumerate(lines):
            lower = line.casefold()
            score = sum(t in lower for t in terms)
            if score or (i == 0 and path_score):
                yield (score*3 + min(path_score, 3), -i)

    return heapq.nlargest(20, matches())


def file_scores(name, lines, blocks, terms, candidate_terms):
    lower_name = name.casefold()
    weight = 3*sum(t in lower_name for t in candidate_terms)
    scores = tuple(weight + sum(t in lower for t in candidate_terms)
                   for _, lower in blocks)
    return scores, line_matches(name, lines, terms)


def search(root, query, max_chars, meta, search_mode="lexical"):
    if search_mode not in ("lexical","semantic","hybrid","rerank"):
        raise ValueError("Expected lexical, semantic, hybrid or rerank")
    started=perf_counter()
    docs=[]
    candidates=[]
    explicit={}
    matched_refs=set()
    parsed_refs = query_plan.file_references(query, limit=65)
    refs = parsed_refs[:64]
    blocks_seen=0
    candidate_terms=list(dict.fromkeys(re.findall(r'\w{2,}',query[:16000].casefold())))[:256]
    block_fn=reranker.named_blocks if search_mode=='rerank' else semantic.blocks
    reason=""
    root = pathlib.Path(root).resolve(strict=True)
    if not root.is_dir() or root==root.parent or root==pathlib.Path.home():
        raise ValueError('Choose a project directory.')
    if not 1000 <= max_chars <= 30000:
        raise ValueError('max_chars must be 1000..30000')
    terms = list(dict.fromkeys(re.findall(r'\w{2,}',query[:512].casefold())))[:16]
    if not terms:
        raise ValueError('Supply keywords or identifiers.')
    stats = dict(entries=0,errors=0,limited=False)
    hits = []
    count = size = 0
    trace = audit_debug.ACTIVE.get()
    audit_debug.mark(trace, "scan")
    scan_started=perf_counter()
    block_ms=0.0
    index_hits=index_misses=score_hits=0
    scan = object()
    score_key = hashlib.sha256(json.dumps([terms, candidate_terms]).encode()).digest()
    for idx,rel in enumerate(sources(root,stats)):
        if idx>=20000 or count>=1500 or size>=16000000:
            stats['limited']=True
            break
        if not eligible(rel):
            continue
        p = root/rel
        try:
            # Tracked files deleted before scanning are normal worktree state.
            if not os.path.lexists(p):
                continue
            if any(linked(q) for q in itertools.takewhile(lambda q:q!=root,[p,*p.parents])):
                continue
            if not p.resolve().is_relative_to(root) or not p.is_file() or p.stat().st_size>250000:
                continue
            before=p.stat()
            with p.open('rb') as stream:
                opened=os.fstat(stream.fileno())
                data=stream.read(250001)
                after=os.fstat(stream.fileno())
            current=p.stat()
            def signature(s):
                return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
            # Windows path and handle stat may report different identity metadata.
            # Compare like with like, and compare identity across APIs on POSIX.
            cross_changed=(os.name!='nt' and signature(before)!=signature(opened))
            if (len(data)>250000 or len(data)!=after.st_size or
                before.st_size!=opened.st_size or cross_changed or
                signature(before)!=signature(current) or signature(opened)!=signature(after) or
                any(linked(q) for q in itertools.takewhile(lambda q:q!=root,[p,*p.parents])) or
                not p.resolve().is_relative_to(root)):
                stats['errors']+=1
                continue
            if size+len(data)>16000000:
                stats['limited']=True
                break
            size += len(data)
            encoding = 'utf-16' if data.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8-sig'
            source = data.decode(encoding)
            if '\0' in source:
                continue
        except (OSError,UnicodeError,RuntimeError):
            stats['errors']+=1
            continue
        count+=1
        sanitized=content_guard.redact(source)
        stats['redacted_files']=stats.get('redacted_files',0)+int(sanitized!=source)
        lines = sanitized.splitlines()
        name = rel.as_posix()
        matched_refs.update(ref for ref in refs if query_plan.matches_file(name,(ref,)))
        if search_mode!="lexical" and stats["mode"]=="git" and not reason:
            block_started=perf_counter()
            is_explicit=query_plan.matches_file(name,refs)
            blocks, scores, reused, scored = candidate_index.CACHE.scored(
                root, name, sanitized.encode('utf-8'), lines, block_fn, scan, score_key,
                lambda blocks: file_scores(name, lines, blocks, terms, candidate_terms))
            index_hits += int(reused)
            index_misses += int(not reused)
            score_hits += int(scored)
            block_scores, best_lines = scores
            for (doc, _), score in zip(blocks, block_scores):
                blocks_seen += 1
                item=(score,-blocks_seen,doc)
                if is_explicit and (name not in explicit or item>explicit[name]):
                    explicit[name]=item
                if len(candidates)<semantic.LIMIT:
                    heapq.heappush(candidates,item)
                elif item>candidates[0]:
                    heapq.heapreplace(candidates,item)
            block_ms+=(perf_counter()-block_started)*1000
        else:
            best_lines = line_matches(name, lines, terms)
        seen=set()
        for score,neg in best_lines:
            i=-neg
            start,end=max(0,i-2),min(len(lines),i+3)
            if seen.intersection(range(start,end)):
                continue
            seen.update(range(start,end))
            chunk=f'{name}:{start+1}-{end}\n'+'\n'.join(
                f'{j+1}: '+(lines[j] if len(lines[j])<=220 else lines[j][:219]+'…') for j in range(start,end))
            hits.append((-score,len(seen),name,i,chunk))
            if len(seen)>=15:
                break
        if len(hits)>500:
            hits=sorted(hits)[:250]
    stats["timings_ms"]={"scan_and_selection":(perf_counter()-scan_started)*1000,"block_selection":block_ms}
    reserved = query_plan.representatives(
        sorted(explicit.values(), reverse=True), refs, lambda item: item[2][0],
        min(64, semantic.LIMIT))
    selected={item[1]:item for item in reserved}
    for item in sorted(candidates,reverse=True):
        if len(selected)>=semantic.LIMIT:
            break
        selected[item[1]]=item
    docs=[item[2] for item in sorted(selected.values(),key=lambda item:-item[1])]
    stats['explicit_matched']=len(explicit)
    stats['explicit_candidates']=sum(query_plan.matches_file(d[0],refs) for d in docs)
    stats['explicit_candidate_files']=len({d[0] for d in docs if query_plan.matches_file(d[0],refs)})
    stats["score_hits"]=score_hits
    stats["index_hits"]=index_hits
    stats["index_misses"]=index_misses
    stats["blocks_seen"]=blocks_seen
    stats["prefiltered"]=blocks_seen>len(docs)
    method="lexical"
    stats["cached"]=0
    if search_mode!="lexical":
        if stats["mode"]!="git":
            reason="git_required"
        elif stats["limited"]:
            reason="scan_limit"
        elif not docs:
            reason=reason or "empty"
        else:
            try:
                stats["names"]=search_mode=="rerank"
                phase=perf_counter()
                audit_debug.mark(trace, "semantic", files=count, blocks=blocks_seen, candidates=len(docs))
                ranked=semantic.rank(root,docs,query,ENGINE,stats)
                stats["timings_ms"]["semantic"]=(perf_counter()-phase)*1000
                meta["semantic_blocks"]=[h[2] for h in sorted(ranked)]
                hits=hybrid.fuse(ranked,docs,query,meta) if search_mode=="hybrid" else ranked
                method=search_mode
                if search_mode=="rerank":
                    try:
                        phase=perf_counter()
                        audit_debug.mark(trace, "rerank", cached=stats["cached"])
                        hits=reranker.RANKER.order(ranked,docs,query)
                        stats["timings_ms"]["rerank"]=(perf_counter()-phase)*1000
                    except Exception as exc:
                        hits=ranked
                        method="semantic"
                        meta["audit_fault"]=audit_debug.fault(exc)
                        reason="rank_"+type(exc).__name__[:20]
            except Exception as exc:
                meta["audit_fault"]=audit_debug.fault(exc)
                reason=type(exc).__name__[:26]
    suffix=f" search={method}"
    if reason:
        suffix+=f" fallback={reason}"
    elif method!="lexical":
        suffix+=f" cached={stats['cached']}/{len(docs)}"
    if stats["prefiltered"]:
        suffix+=f" candidates={len(docs)}/{blocks_seen}"
    meta["search"]=method
    meta["fallback_reason"]=reason
    output=''
    meta.update(stats, files=count, chunks=[], root=str(root))
    n=0
    meta["ranked_files"]=list(dict.fromkeys(h[-3] for h in sorted(hits)))
    ordered=sorted(hits)
    adaptive = search_mode == "rerank" and method in ("rerank", "semantic") and bool(explicit)
    limit = 4
    if adaptive:
        chunks, keys = query_plan.priority_chunks(ranked, ordered, explicit, refs, max_chars-190)
        meta["chunks"] = chunks
        n = len(chunks)
        output = "".join(chunk + "\n\n" for chunk in chunks)
        ordered = [hit for hit in ordered if (hit[2], hit[3]) not in keys]
        limit = n + 4
    for *_,chunk in ordered:
        if method=="hybrid" and n<3:
            slots=min(3,len(meta["ranked_files"]))-n
            allowance=(max_chars-190-len(output))//max(1,slots)-2
            if allowance>60 and len(chunk)>allowance:
                chunk=chunk[:allowance-1]+"…"
        if method!="lexical" and n >= (limit if method=="rerank" or adaptive else 5):
            break
        if method!="lexical" and len(chunk)>max_chars-200 and not n:
            chunk=chunk[:max_chars-201]+"…"
        if len(output)+len(chunk)+2<=max_chars-190:
            output+=chunk+'\n\n'
            meta["chunks"].append(chunk)
            n+=1
    if method=="rerank" and meta["semantic_blocks"]:
        reranker.anchor(meta["chunks"],meta["semantic_blocks"][0])
        output="\n\n".join(meta["chunks"])
    returned={chunk.split("\n",1)[0].rsplit(":",1)[0] for chunk in meta["chunks"]}
    meta["explicit_output_files"]=sum(name in explicit for name in returned)
    meta["explicit_missing_files"]=max(0,len(explicit)-meta["explicit_output_files"])
    meta["explicit_refs_limited"] = len(parsed_refs) > 64 or len(query) > 32000
    meta["explicit_requested_refs"]=len(refs)
    meta["explicit_unmatched_refs"]=len(set(refs)-matched_refs)
    meta["explicit_missing_refs"]=sum(not any(query_plan.matches_file(name,(ref,)) for name in returned) for ref in refs)
    header=(f"Eco {VERSION} mode={stats['mode']}{suffix} files={count} snippets={n} "
            f"errors={stats['errors']} limited={int(stats['limited'])} partial chars=00000\n")
    result=header+(output.rstrip() or 'No excerpts fit. Check keywords and scope.')
    stats['timings_ms']['total']=(perf_counter()-started)*1000
    return result.replace('chars=00000',f'chars={len(result):05}',1)

def context(root, query, max_chars=12000):
    return search(root,query,max_chars,{})


meter = Meter()


def tool(name, desc, props, required=()):
    return dict(name=name,description=desc,inputSchema=dict(
        type="object",properties=props,required=list(required),additionalProperties=False))


STRING = {"type":"string"}
ID = {"type":"integer","minimum":1}
TOOLS = [
    tool("eco_model_status","Inspect local llama-server, GPU 0 and model without starting.",{}),
    tool("eco_model_control","Explicit local embedding smoke test or stop both owned servers.",
         {"action":{"type":"string","enum":["start","stop"]}},("action",)),
    tool("eco_context","Lexical by default. Explicit rerank uses local embedding and BF16 on tracked Git files.",
         dict(root=STRING,query=STRING,search_mode={"type":"string","enum":["lexical","semantic","hybrid","rerank"]},max_chars=dict(ID,minimum=1000,maximum=30000)),
         ("root","query")),
    tool("eco_stats","Current MCP process context counters.",{}),
    tool("eco_history","Recent Eco calls across processes, newest first.",
         dict(limit=dict(ID,maximum=50))),
    tool("eco_benchmark","Compare two successful Eco history IDs for the same task.",
         dict(baseline=ID,candidate=ID),("baseline","candidate"))
]


def model_status():
    return dict(ENGINE.status(),reranker=reranker.RANKER.status())


def model_control(action):
    if action=="stop":
        candidate_index.CACHE.clear()
        try:
            reranker.RANKER.stop()
        finally:
            ENGINE.control(action)
        return dict(running=False,reranker_running=False)
    return ENGINE.control(action)


def audit_record(meta, failed):
    """Emit only fixed categories and counts, never request or response text."""
    mode = meta.get("search")
    reason = meta.get("fallback_reason", "")
    known = {"git_required", "scan_limit", "empty", "TimeoutError", "MemoryError",
             "RuntimeError", "ValueError", "FileNotFoundError", "OSError",
             "ConnectionRefusedError", "OperationalError", "DatabaseError"}
    if reason and reason.removeprefix("rank_") not in known:
        reason = "other"
    return dict(mode=mode if mode in ("lexical", "semantic", "hybrid", "rerank") else "unknown",
                failed=failed, fallback=reason, snippets=len(meta.get("chunks", [])),
                errors=meta.get("errors", 0), limited=meta.get("limited", False))


def call(name, args, audit_trace=None):
    failed = False
    meta = {}
    if audit_trace is not None:
        audit_debug.mark(audit_trace, "validate")
    start = perf_counter()
    try:
        schema = next((t["inputSchema"] for t in TOOLS if t["name"]==name),None)
        if not schema or not isinstance(args,dict) or set(args)-schema["properties"].keys():
            raise ValueError("Unknown tool or arguments")
        if name=="eco_context":
            if type(args.get("max_chars",12000)) is not int:
                raise ValueError("Expected integer max_chars")
            if not all(isinstance(args.get(k),str) for k in ("root","query")):
                raise ValueError("Expected string root and query")
            audit_debug.mark(audit_trace, "root", requested_rerank=args.get("search_mode") == "rerank")
            if audit_trace is not None and pathlib.Path(args["root"]).resolve() != pathlib.Path.cwd().resolve():
                raise ValueError("Audit root must match the current project")
            token = audit_debug.ACTIVE.set(audit_trace)
            try:
                text = search(args["root"], args["query"], args.get("max_chars",12000),
                              meta, args.get("search_mode","lexical"))
            finally:
                audit_debug.ACTIVE.reset(token)
        else:
            func = {"eco_model_status":model_status,"eco_model_control":model_control,
                    "eco_history":meter.read,"eco_stats":meter.stats,
                    "eco_benchmark":meter.benchmark}[name]
            text = json.dumps(func(**args),separators=(",",":"))
    except Exception as exc:
        failed = True
        meta["audit_fault"] = audit_debug.fault(exc)
        text = ("Eco error: " + meta["audit_fault"]["category"]) if audit_trace is not None else (str(exc) or "Tool error")
    if name=="eco_context":
        try:
            audit_debug.mark(audit_trace, "telemetry", failed=failed, fault=meta.get("audit_fault"),
                             elapsed_ms=round((perf_counter()-start)*1000),
                             timings_ms={k:round(v, 2) for k,v in meta.get("timings_ms",{}).items()})
            meter.record(meta,text,failed,(perf_counter()-start)*1000)
        except Exception:
            meter.totals["unsaved"] += 1
        if audit_trace is not None:
            audit_debug.mark(audit_trace, "trace_write")
            try:
                with audit_trace.open("a", encoding="utf-8") as stream:
                    print(json.dumps(audit_record(meta, failed)), file=stream)
            except OSError as exc:
                audit_debug.mark(audit_trace, "trace_write", fault=audit_debug.fault(exc))
                raise
            audit_debug.mark(audit_trace, "trace_saved")
    return {"isError":failed,"content":[{"type":"text","text":text}]}


def handle(m, audit_trace=None):
    method=m.get("method")
    args=m.get("params",{})
    if method in ("initialize", "tools/list", "tools/call"):
        audit_debug.mark(audit_trace, method)
    if method=="initialize":
        return dict(protocolVersion=args.get("protocolVersion","2024-11-05"),
                    capabilities={"tools":{}},serverInfo=dict(name="codex-eco",version=VERSION))
    if method=="ping":
        return {}
    if method=="tools/list":
        if audit_trace is not None:
            # Scope the hints to the project-bound audit server. The normal
            # server accepts caller-specified roots and retains its own policy.
            context = next(t for t in TOOLS if t["name"] == "eco_context")
            return dict(tools=[dict(context, annotations={
                "readOnlyHint": True, "destructiveHint": False, "openWorldHint": False,
            })])
        return dict(tools=TOOLS)
    if method=="tools/call":
        if audit_trace is not None and args.get("name") != "eco_context":
            raise ValueError("Audit only supports eco_context")
        return call(args.get("name"),args.get("arguments",{}),audit_trace)
    raise ValueError("Unknown method")


if __name__=="__main__":
    trace = None
    if len(sys.argv) == 3 and sys.argv[1] == "--audit-trace":
        trace = pathlib.Path(sys.argv[2])
        audit_debug.mark(trace, "startup")
        try:
            audit_debug.mark(trace, "startup", environment=audit_debug.environment())
        except OSError as exc:
            audit_debug.mark(trace, "startup", fault=audit_debug.fault(exc))
    for line in sys.stdin.buffer:
        try:
            m=json.loads(line)
        except ValueError:
            continue
        if not isinstance(m,dict) or "id" not in m:
            continue
        reply=dict(jsonrpc="2.0",id=m["id"])
        try:
            reply["result"]=handle(m, trace)
        except Exception as exc:
            audit_debug.mark(trace, "reply", fault=audit_debug.fault(exc))
            reply["error"]=dict(code=-32603,message=audit_debug.category(exc) if trace else str(exc))
        print(json.dumps(reply,ensure_ascii=True),flush=True)
        audit_debug.mark(trace, "reply", ok="result" in reply)
    audit_debug.mark(trace, "shutdown")
