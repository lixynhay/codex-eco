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

def file_references(query, limit=64):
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
        if len(refs)>=limit:
            break
    return tuple(refs)

def matches_file(name,refs):
    if os.name=="nt":
        name=name.casefold()
    return any(name==r or ("/" not in r and name.rsplit("/",1)[-1]==r) for r in refs)


def representatives(items, refs, name_of, limit=64):
    """Prefer one file per reference before additional basename matches."""
    chosen = []
    remaining = set(refs)
    extras = []
    for item in items:
        name = name_of(item)
        matched = {ref for ref in remaining if matches_file(name, (ref,))}
        if matched:
            remaining -= matched
            chosen.append(item)
        else:
            extras.append(item)
        if len(chosen) == limit:
            break
    return (chosen + extras)[:limit]


def fit_chunk(hit, allowance):
    """Clip the body while keeping a real source line and its correct range."""
    _, _, name, start, chunk = hit
    if len(chunk) <= allowance:
        return chunk
    lines = chunk.partition("\n")[2].split("\n")
    first = next((i for i, line in enumerate(lines) if line.partition(": ")[2].strip()), None)
    if first is None:
        return None
    begin = start + first + 1
    # Prefer complete numbered lines. Only shorten a line if none fit.
    for count in range(len(lines)-first, 0, -1):
        header = f"{name}:{begin}-{begin+count-1}\n"
        body = "\n".join(lines[first:first+count])
        if len(header) + len(body) <= allowance:
            return header + body
    prefix = header + f"{begin}: "
    room = allowance - len(prefix) - 1
    if room < 1:
        return None
    return prefix + lines[first].partition(": ")[2].lstrip()[:room] + "…"


def priority_chunks(ranked, ordered, explicit, refs, budget):
    best = {}
    for hit in ordered + sorted(ranked):
        if hit[2] in explicit:
            best.setdefault(hit[2], hit)
    priority = representatives(best.values(), refs, lambda hit: hit[2])
    # Reserve space for useful excerpts first. Share spare characters across
    # remaining files, returning unused space when a short chunk fits.
    planned = []
    reserve = 0
    for hit in priority:
        header = hit[-1].partition("\n")[0]
        minimum = min(len(hit[-1]), len(header) + 65) + 2
        if reserve + minimum <= budget:
            planned.append((hit, minimum))
            reserve += minimum
    spare = budget - reserve
    chunks = []
    keys = set()
    for i, (hit, minimum) in enumerate(planned):
        allowance = minimum + spare // (len(planned) - i)
        chunk = fit_chunk(hit, allowance - 2)
        if chunk:
            chunks.append(chunk)
            keys.add((hit[2], hit[3]))
        spare += minimum - (len(chunk) + 2 if chunk else 0)
    return chunks, keys


def coverage(meta):
    """Aggregate only. Presence of an excerpt does not establish relevance."""
    keys = ("explicit_matched", "explicit_candidate_files", "explicit_output_files",
            "explicit_missing_files", "explicit_requested_refs", "explicit_unmatched_refs",
            "explicit_missing_refs", "score_hits")
    result = {key: meta.get(key, 0) for key in keys}
    result["explicit_refs_limited"] = meta.get("explicit_refs_limited", False)
    requested = result["explicit_requested_refs"]
    covered = requested - result["explicit_missing_refs"]
    result["explicit_covered_refs"] = covered
    result["explicit_coverage_pct"] = round(100*covered/requested, 2) if requested else None
    return result
