"""Process-local block cache; never trusts timestamps or persists source."""
import hashlib
from collections import OrderedDict
from threading import RLock

class BlockCache:
    def __init__(self, budget=64*1024*1024):
        self.budget=budget
        self.bytes=0
        self.rows=OrderedDict()
        self.lock=RLock()

    def get(self, root, name, data, lines, builder):
        key=(str(root),name,builder)
        digest=hashlib.sha256(data).digest()
        with self.lock:
            old=self.rows.pop(key,None)
            if old:
                self.bytes-=old[2]
                if old[0]==digest:
                    self.rows[key]=old
                    self.bytes+=old[2]
                    return old[1],True
            blocks=tuple((doc,doc[3].casefold()) for doc in builder(name,lines))
            # Conservative estimate for strings and tuple overhead, not RSS.
            cost=sum(512+4*(sum(len(x) for x in doc if isinstance(x,str))+len(lower)) for doc,lower in blocks)+512
            if cost<=self.budget:
                while self.rows and self.bytes+cost>self.budget:
                    _,entry=self.rows.popitem(last=False)
                    self.bytes-=entry[2]
                self.rows[key]=(digest,blocks,cost)
                self.bytes+=cost
            return blocks,False

    def clear(self):
        with self.lock:
            self.rows.clear()
            self.bytes=0

CACHE=BlockCache()
