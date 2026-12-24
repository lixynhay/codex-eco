import json, sys, pathlib, subprocess, re
import os, stat, itertools, collections, heapq, shutil

EXT = set(".py .ts .tsx .js .jsx .go .rs .java .cs .cpp .c .h .rb .php .vue .svelte .ps1 .psm1 .bat .cmd .sh .kt .kts .gradle .md".split())
SKIP = set("vendor node_modules secrets credentials build dist snapshots system-images cache __pycache__".split())

def eligible(rel):
    parts = rel.parts
    if not parts or rel.is_absolute() or rel.drive or '..' in parts:
        return False
    if tuple(x.lower() for x in parts[:2]) == ('.android', 'avd'):
        return len(parts)==4 and parts[2].lower().endswith('.avd') and parts[3].lower()=='config.ini'
    if any(x.startswith('.') or x.lower() in SKIP for x in parts):
        return False
    if re.search(r'password|credential|secret|private.key|access.token', rel.name, re.I):
        return False
    return rel.suffix.lower() in EXT or rel.name.lower() in ('source.properties','config.ini')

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
                        elif entry.name.startswith('.'):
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

def context(root, query, max_chars=12000):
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
    for idx,rel in enumerate(sources(root,stats)):
        if idx>=20000 or count>=1500 or size>=16000000:
            stats['limited']=True
            break
        if not eligible(rel):
            continue
        p = root/rel
        try:
            if any(linked(q) for q in itertools.takewhile(lambda q:q!=root,[p,*p.parents])):
                continue
            if not p.resolve().is_relative_to(root) or not p.is_file() or p.stat().st_size>250000:
                continue
            data = p.read_bytes()
            size += len(data)
            encoding = 'utf-16' if data.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8-sig'
            source = data.decode(encoding)
            if '\0' in source:
                continue
        except (OSError,UnicodeError,RuntimeError):
            stats['errors']+=1
            continue
        count+=1
        lines = source.splitlines()
        name = rel.as_posix()
        path_score = sum(t in name.casefold() for t in terms)
        def matches():
            for i,line in enumerate(lines):
                lower=line.casefold()
                score=sum(t in lower for t in terms)
                if score or (i==0 and path_score):
                    yield (score*3+min(path_score,3),-i)
        seen=set()
        for score,neg in heapq.nlargest(20,matches()):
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
    output=''
    n=0
    for *_,chunk in sorted(hits):
        if len(output)+len(chunk)+2<=max_chars-150:
            output+=chunk+'\n\n'
            n+=1
    header=(f"Eco 0.1.1 mode={stats['mode']} files={count} snippets={n} "
            f"errors={stats['errors']} limited={int(stats['limited'])} partial chars=00000\n")
    result=header+(output.rstrip() or 'No excerpts fit. Check keywords and scope.')
    return result.replace('chars=00000',f'chars={len(result):05}',1)

def handle(m):
    method=m.get('method'); args=m.get('params',{})
    if method=='initialize': return {'protocolVersion':args.get('protocolVersion','2024-11-05'),'capabilities':{'tools':{}},'serverInfo':{'name':'codex-eco','version':'0.1.1'}}
    if method=='ping': return {}
    if method=='tools/list': return {'tools':[{'name':'eco_context','description':'Bounded lexical search of Git tracked sources or ordinary folders. Use specific identifiers.','inputSchema':{'type':'object','properties':{'root':{'type':'string'},'query':{'type':'string'},'max_chars':{'type':'integer'}},'required':['root','query']}}]}
    if method=='tools/call' and args.get('name')=='eco_context':
        try: return {'content':[{'type':'text','text':context(**args['arguments'])}]}
        except Exception as e: return {'isError':True,'content':[{'type':'text','text':str(e)}]}
    raise ValueError('Unknown method')
if __name__=='__main__':
    for line in sys.stdin:
        try: m=json.loads(line)
        except ValueError: continue
        if 'id' not in m: continue
        reply={'jsonrpc':'2.0','id':m['id']}
        try: reply['result']=handle(m)
        except Exception as e: reply['error']={'code':-32603,'message':str(e)}
        print(json.dumps(reply,ensure_ascii=True),flush=True)
