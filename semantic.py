import query_plan
"""Small tracked projects only. No raw text in the on-disk vector cache."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import math
import os
import sqlite3
import struct
import time

from engine import EXPECTED

LIMIT = 512
PACK = struct.Struct("<1024f")


def blocks(name, lines):
    for start in range(0,len(lines),10):
        group = lines[start:start+10]
        if not any(s.strip() for s in group):
            continue
        clipped = [s if len(s)<=160 else s[:159]+"…" for s in group]
        body = "\n".join(f"{i}: {s}" for i,s in enumerate(clipped,start+1))
        yield (name,start,f"{name}:{start+1}-{start+len(group)}\n"+body,
               (name+"\n"+"\n".join(clipped)).encode()[:3000].decode("utf8","ignore"))


def unit(vec):
    if len(vec)!=1024:
        raise ValueError("Invalid dimensions")
    length=math.hypot(*vec)
    if not math.isfinite(length) or length==0:
        raise ValueError("Invalid vector")
    return [v/length for v in vec]


def cache(root,namespace='vectors'):
    base = os.getenv("ECO_DATA_DIR") or Path(os.getenv("LOCALAPPDATA") or
                                            Path.home()/".local"/"share")/"CodexEco"
    folder = Path(base)/namespace
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    file = sha256(os.fsencode(root)).hexdigest()+".sqlite3"
    return sqlite3.connect(folder/file, timeout=0.2)


def rank(root, docs, query, engine, stats):
    deadline = time.monotonic()+25
    try:
        with closing(cache(root,'vectors_names') if stats.get('names') else cache(root)) as db:
            return rank_db(db, docs, query, engine, stats, deadline)
    except sqlite3.DatabaseError as exc:
        code=getattr(exc,"sqlite_errorcode",0) or 0
        if code & 255 not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
            raise
        stats["cached"]=0
        stats["cache_degraded"]=True
        with closing(sqlite3.connect(":memory:")) as db:
            return rank_db(db, docs, query, engine, stats, deadline)


def rank_db(db, docs, query, engine, stats, deadline):
    db.execute("CREATE TABLE IF NOT EXISTS vectors(k BLOB PRIMARY KEY,v BLOB)")
    prompt = ("Instruct: Retrieve source code or documentation relevant to the question"
              +"\nQuery: "+query_plan.neural_query(query))
    def check_budget():
        if time.monotonic()>=deadline:
            raise TimeoutError("Index budget")
    def encode(s):
        check_budget()
        vector=unit(engine.embed(s))
        check_budget()
        return vector
    timings=stats.setdefault("timings_ms",{})
    phase=time.perf_counter()
    q = encode(prompt)
    timings["query_embedding"]=(time.perf_counter()-phase)*1000
    lookup_ms=embedding_ms=0.0
    hits=[]
    active=set()
    writes=0
    for name,start,chunk,text in docs:
        check_budget()
        key=sha256((EXPECTED+"\0v1\0"+text).encode()).digest()
        active.add(key)
        phase=time.perf_counter()
        row=db.execute("SELECT v FROM vectors WHERE k=?",(key,)).fetchone()
        lookup_ms+=(time.perf_counter()-phase)*1000
        vector=None
        if row:
            try:
                vector=unit(PACK.unpack(row[0]))
                stats["cached"]+=1
            except (ValueError,TypeError,struct.error):
                pass
        if vector is None:
            phase=time.perf_counter()
            vector=encode(text)
            embedding_ms+=(time.perf_counter()-phase)*1000
            db.execute("INSERT OR REPLACE INTO vectors VALUES (?,?)",(key,PACK.pack(*vector)))
            writes+=1
            if writes%8==0:
                db.commit()
        score=math.fsum(a*b for a,b in zip(q,vector))
        hits.append((-score,0,name,start,chunk))
    if not stats.get("prefiltered"):
        stale=[(k,) for k, in db.execute("SELECT k FROM vectors") if k not in active]
        db.executemany("DELETE FROM vectors WHERE k=?",stale)
    else:
        # Bound cache growth without treating unselected blocks as deleted.
        db.execute("DELETE FROM vectors WHERE rowid IN (SELECT rowid FROM vectors ORDER BY rowid DESC LIMIT -1 OFFSET 8192)")
    check_budget()
    db.commit()
    check_budget()
    timings["cache_lookup"]=lookup_ms
    timings["document_embedding"]=embedding_ms
    return hits
