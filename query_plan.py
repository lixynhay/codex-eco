"""Deterministic bounded query representation for local neural retrieval."""
def neural_query(query):
    if len(query)<=1536:
        return query
    # Preserve the goal, middle requirements and final acceptance criteria.
    middle=len(query)//2
    return query[:600]+"\n…\n"+query[middle-200:middle+200]+"\n…\n"+query[-530:]

import re

def file_references(query):
    refs=re.findall(r"(?<![\w/])(?:[\w.-]+/)*[\w-]+\.(?:py|js|ts|tsx|html|css|xml|json|ya?ml|toml|conf|md|sh|ps1|sql|rst|mdx)\b|\b(?:Dockerfile|Makefile)\b",query[:32000],re.I)
    return tuple(dict.fromkeys(x.casefold() for x in refs))[:64]

def matches_file(name,refs):
    name=name.casefold()
    return any(name==r or ("/" not in r and name.rsplit("/",1)[-1]==r) for r in refs)
