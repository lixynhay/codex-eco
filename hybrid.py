"""Fuse independent file rankings. No project names or expected paths."""
import re
from collections import defaultdict
from pathlib import PurePosixPath

# Small optional vocabulary for Russian operational questions, not a translator.
ALIASES = {
    "заверш": "stop terminate shutdown exit kill finish",
    "остан": "stop shutdown halt terminate",
    "отключ": "disable disconnect off",
    "удал": "delete remove drop",
    "снима": "remove clear unset",
    "запуск": "start launch run",
    "ожида": "wait await ready",
    "загруз": "load boot startup",
    "сохран": "save store persist",
    "памят": "memory ram heap",
    "настрой": "config settings options",
    "провер": "check verify validate test",
    "ошиб": "error exception failure",
    "подключ": "connect connection",
    "созда": "create add new",
    "обнов": "update refresh",
    "обработ": "handle handler process",
    "чита": "read parse",
    "запис": "write record",
    "порт": "port ports",
    "эмулятор": "emulator",
    "проброс": "forward reverse redirect",
}


def tokens(s):
    s=re.sub(r"([a-z0-9])([A-Z])",r"\1 \2",s)
    return set(re.findall(r"[^\W_]{2,}",s.casefold()))


def terms(query):
    words=tokens(query[:512])
    weights={word:1.0 for word in words}
    for prefix,aliases in ALIASES.items():
        if any(word.startswith(prefix) for word in words):
            for alias in aliases.split():
                weights.setdefault(alias,0.65)
    return weights


def fuse(ranked, docs, query, meta):
    weights=terms(query)
    def score(s):
        return sum(weights.get(t,0) for t in sorted(tokens(s)))
    groups=defaultdict(list)
    for hit in sorted(ranked):
        groups[hit[2]].append(hit)
    bodies={(name,start):score(text.partition("\n")[2]) for name,start,_,text in docs}
    sparse={}
    for name,rows in groups.items():
        path=PurePosixPath(name)
        sparse[name]=3*score(path.stem)+score(str(path.parent))+max(
            bodies[name,h[3]] for h in rows)
    lexical=sorted((p for p in sparse if sparse[p]>0),key=lambda p:(-sparse[p],p))
    sem={name:i for i,name in enumerate(groups,1)}
    lex={name:i for i,name in enumerate(lexical,1)}
    meta["sparse_order"]=lexical
    def rrf(name):
        return 1/(8+sem[name])+(1/(8+lex[name]) if name in lex else 0)
    order=sorted(groups,key=lambda name:(-rrf(name),sem[name]))
    results=[]
    for i,name in enumerate(order):
        rows=groups[name]
        # Prefer passages supported by both retrieval channels.
        rows=sorted(enumerate(rows),key=lambda x:(
            -(1/(3+x[0])+0.07*min(3,bodies[name,x[1][3]])),x[0]))
        for j,(_,hit) in enumerate(rows):
            results.append((i if not j and i<3 else 3+j+i,name,hit[3],hit[-1]))
    return sorted(results)
