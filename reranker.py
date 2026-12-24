import query_plan
"""Local two-slot BF16 scorer. Used only on explicit rerank calls."""
import atexit
import audit_debug
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import subprocess
import threading
import time

import engine
import semantic
def owners(lines):
    """Assign each physical line its innermost Python definition."""
    import ast
    tree=ast.parse("\n".join(lines))
    result=[""]*len(lines)
    def visit(node,parent):
        if isinstance(node,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef)):
            parent=(parent+"."+node.name).strip(".")
            first=min([node.lineno]+[d.lineno for d in node.decorator_list])-1
            result[first:node.end_lineno]=[parent]*(node.end_lineno-first)
        for child in ast.iter_child_nodes(node):
            visit(child,parent)
    visit(tree,"")
    return result

from contextlib import contextmanager
import socket
import hashlib
import http.client

MODEL="Qwen3-Reranker-0.6B-bf16.gguf"
SHA="dc76626a066d6ffd1f0ac2c81e61d1cb19d2f8d3ce1d281ad9dc98f6d80f342f"


def post(port,route,payload):
    conn=http.client.HTTPConnection("127.0.0.1",port,timeout=45)
    try:
        conn.request("POST",route,json.dumps(payload),{"Content-Type":"application/json"})
        response=conn.getresponse()
        data=response.read(2097152)
        if response.status!=200:
            raise RuntimeError(f"{route} HTTP {response.status}")
        return json.loads(data)
    finally:
        conn.close()


def ids(port,text):
    tokens=post(port,"/tokenize",dict(content=text,add_special=False,parse_special=True))["tokens"]
    if len(tokens)!=1 or type(tokens[0])!=int:
        raise ValueError(f"Expected single token: {text}")
    return tokens[0]


def init_ids(port):
    global LABELS
    LABELS=[ids(port,k) for k in ("yes","no")]
    if len(set(LABELS))!=2:
        raise ValueError("Identical label IDs")
    for marker in ("<|im_start|>","<|im_end|>"):
        ids(port,marker)


def score(port,query,doc,check=False):
    # Qwen3-Reranker chat framing and next-token scoring.
    # https://huggingface.co/Qwen/Qwen3-Reranker-0.6B
    prompt=('<|im_start|>system\nJudge whether the Document meets the requirements based on the Query '
            'and the Instruct provided. Note that the answer can only be "yes" or "no".'
            '<|im_end|>\n<|im_start|>user\n'
            '<Instruct>: Retrieve a relevant passage that directly answers the question.\n'
            '<Query>: '+query+'\n<Document>: '+doc+
            '<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n')
    def read(bias):
        payload=dict(prompt=prompt,n_predict=1,n_probs=32,cache_prompt=True,
                     post_sampling_probs=bool(bias),temperature=1.0,seed=42,
                     samplers=["temperature"],top_k=0,top_p=1.0,min_p=0.0,
                     repeat_penalty=1.0,stream=False,return_tokens=True)
        if bias:
            payload["logit_bias"]=[[i,bias] for i in LABELS]
        reply=post(port,"/completion",payload)
        if reply.get("truncated"):
            raise RuntimeError("Prompt truncated")
        probs=reply.get("completion_probabilities") or reply.get("probs")
        if not probs:
            raise RuntimeError("Missing completion probabilities")
        item=probs[0]
        if item.get("top_probs"):
            values={r["id"]:math.log(r["prob"]) for r in item["top_probs"]
                    if r.get("prob") is not None and 0<r["prob"]<=1}
        elif item.get("top_logprobs"):
            values={r["id"]:r["logprob"] for r in item["top_logprobs"]}
        else:
            raise RuntimeError("No top_probs or top_logprobs")
        if all(i in values for i in LABELS):
            y,n=(values[i] for i in LABELS)
            if all(type(v) in (float,int) and math.isfinite(v) for v in (y,n)):
                return y-n
        return None

    raw=read(0) if check else None
    shifted=read(32.0)
    if shifted is None:
        raise RuntimeError("Both label probabilities required after equal bias")
    if check:
        other=read(48.0)
        if other is None or abs(other-shifted)>0.20:
            raise RuntimeError("Inconsistent equal-bias results")
        if raw is not None and abs(raw-shifted)>0.20:
            raise RuntimeError("Raw and shifted scores disagree")
        return {"score":shifted,"raw":raw,"second_bias":other}
    return shifted


def scores(port,query,docs):
    return [score(port,query,doc) for doc in docs]


def probe(port, *, stop_on_timeout=False):
    tests=[("Which city is the capital of Italy?", "Rome is the capital of Italy.",
            "A triangle has three sides."),
           ("Как узнать длину списка в Python?", "count = len(items)",
            "import time; time.sleep(2)"),
           ("How to sort a list?", "result = sorted(items)", "result = len(items)"),
           ("Как получить количество элементов?", "result = len(items)", "result = sorted(items)")]
    checks=[]
    for q,good,bad in tests:
        attempts=[]
        for doc in (good,bad,bad,good):
            try:
                attempts.append(score(port,q,doc,check=True))
            except Exception as exc:
                if stop_on_timeout and isinstance(exc,TimeoutError):
                    raise
                attempts.append({"error":str(exc)[:160]})
        a,b,c,d=[item.get("score") for item in attempts]
        valid=None not in (a,b,c,d)
        raw_count=sum(x.get("raw") is not None for x in attempts)
        checks.append(dict(query=q,attempts=attempts,raw_checks=raw_count,
                           passed=valid and raw_count>=1 and a>b and d>c))
    return checks


@contextmanager
def local(engine,path,slots):
    exe=engine.executable("llama-server")
    if not exe:
        raise RuntimeError("llama-server not found")
    audit_debug.phase("rerank_verify")
    with path.open("rb") as f:
        hasher=hashlib.sha256()
        for block in iter(lambda: f.read(1048576),b""):
            hasher.update(block)
        digest=hasher.hexdigest()
    if digest!=SHA:
        raise ValueError("BF16 SHA-256 mismatch. Expected Mungert/"+MODEL)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    command=[exe,"-m",str(path.resolve()),"--host","127.0.0.1","--port",str(port),
             "--device","CUDA0","-ngl","99","-c",str(4096*slots),"-np",str(slots)]
    audit_debug.phase("rerank_spawn")
    proc=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                          creationflags=engine.FLAGS)
    try:
        end=time.monotonic()+60
        while True:
            if proc.poll() is not None:
                raise RuntimeError("llama-server exited; check GGUF completion support and stderr")
            if time.monotonic()>end:
                raise TimeoutError("BF16 startup timeout")
            try:
                if engine.request(port,"/health").get("status")=="ok":
                    break
            except (OSError,ValueError,http.client.HTTPException):
                pass
            time.sleep(.2)
        audit_debug.phase("rerank_ready")
        yield port,proc
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(5)


def named_blocks(name,lines):
    labels=[]
    if name.lower().endswith(".py"):
        try:
            labels=owners(lines)
        except (SyntaxError,ValueError,RecursionError):
            pass
    for path,start,chunk,text in semantic.blocks(name,lines):
        names=list(dict.fromkeys(x for x in labels[start:start+10] if x))
        if names:
            prefix="Python: "+", ".join(names)[:180]+"\n"
            text=(path+"\n"+prefix+text.partition("\n")[2]).encode()[:3000].decode("utf8","ignore")
        yield path,start,chunk,text


def model_path():
    return Path(os.getenv("ECO_RERANK_PATH") or engine.model_path().with_name(MODEL))


class Ranker:
    def __init__(self,idle=300):
        self.lock=threading.RLock()
        self.idle=idle
        self.timer=self.proc=self.ctx=self.port=None
        self.deadline=0

    def live(self):
        return self.proc is not None and self.proc.poll() is None

    def status(self):
        with self.lock:
            p=model_path()
            return dict(running=self.live(),model_present=p.is_absolute() and p.is_file(),
                        slots=2,idle_seconds_left=max(0,round(self.deadline-time.monotonic())) if self.live() else 0)

    def stop(self):
        with self.lock:
            if self.timer:
                self.timer.cancel()
                self.timer=None
            ctx=self.ctx
            self.ctx=self.proc=self.port=None
            if ctx:
                ctx.__exit__(None,None,None)

    def schedule(self):
        if self.timer:
            self.timer.cancel()
        remaining=self.deadline-time.monotonic()
        if remaining<=0:
            self.stop()
            return
        self.timer=threading.Timer(remaining,self.expire)
        self.timer.daemon=True
        self.timer.start()

    def expire(self):
        with self.lock:
            if self.live():
                self.schedule()

    def launch(self):
        self.stop()
        p=model_path()
        if not p.is_absolute() or not p.is_file():
            raise FileNotFoundError("Set ECO_RERANK_PATH")
        card=engine.gpu()
        audit_debug.phase("rerank_gpu", free_mib=card["free_mib"] if card else None)
        if not card or card["free_mib"]<2560:
            raise MemoryError("Insufficient free GPU memory")
        ctx=local(engine,p,2)
        self.port,self.proc=ctx.__enter__()
        self.ctx=ctx
        try:
            audit_debug.phase("tokenizer")
            init_ids(self.port)
            audit_debug.phase("self_test")
            if not all(item["passed"] for item in probe(self.port,stop_on_timeout=True)):
                raise ValueError("BF16 relevance check failed")
        except BaseException:
            self.stop()
            raise

    def order(self,ranked,docs,query):
        rows=sorted(ranked)[:8]
        texts={(name,i):text for name,i,_,text in docs}
        with self.lock:
            try:
                if not self.live():
                    self.launch()
                def evaluate(hit):
                    if not self.live():
                        raise RuntimeError("Reranker exited")
                    return score(self.port,query_plan.neural_query(query),texts[hit[2],hit[3]])
                audit_debug.phase("scoring", candidates=len(rows))
                with ThreadPoolExecutor(max_workers=2) as pool:
                    values=list(pool.map(evaluate,rows))
                self.deadline=time.monotonic()+self.idle
                self.schedule()
            except Exception:
                self.stop()
                raise
        return [(i,0,*rows[j][2:]) for i,j in enumerate(sorted(range(len(rows)),key=lambda j:-values[j]))]


RANKER=Ranker()
atexit.register(RANKER.stop)


def anchor(chunks,first):
    paths=[s.split("\n",1)[0].rsplit(":",1)[0] for s in chunks]
    if first in list(dict.fromkeys(paths))[:3]:
        chunks.insert(0,chunks.pop(paths.index(first)))
