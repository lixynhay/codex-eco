"""Deterministic bounded query representation for local neural retrieval."""
def neural_query(query):
    if len(query)<=1536:
        return query
    # Preserve the goal, middle requirements and final acceptance criteria.
    middle=len(query)//2
    return query[:600]+"\n…\n"+query[middle-200:middle+200]+"\n…\n"+query[-530:]

import re
import os

EXTENSIONS = frozenset(".py .ts .tsx .js .jsx .go .rs .java .cs .cpp .c .h .rb .php .vue .svelte .ps1 .psm1 .bat .cmd .sh .kt .kts .gradle .md .html .htm .css .scss .xml .yaml .yml .json .toml .conf .sql .rst .mdx .ini .properties .txt".split())

def file_references(query):
    refs=[]
    for match in re.finditer(r"(?<![\w./\\:-])(?:\./)?(?:[\w.-]+[/\\])*[\w.-]+",query[:32000]):
        name=match.group().replace("\\","/").removeprefix("./").rstrip(".")
        leaf=name.rsplit("/",1)[-1]
        lower=leaf.lower()
        if ".." in name.split("/") or name.startswith("/"):
            continue
        if not (os.path.splitext(lower)[1] in EXTENSIONS or lower in ("dockerfile","makefile") or lower.startswith("dockerfile.")):
            continue
        if os.name=="nt":
            name=name.casefold()
        if name not in refs:
            refs.append(name)
        if len(refs)>=64:
            break
    return tuple(refs)

def matches_file(name,refs):
    if os.name=="nt":
        name=name.casefold()
    return any(name==r or ("/" not in r and name.rsplit("/",1)[-1]==r) for r in refs)
