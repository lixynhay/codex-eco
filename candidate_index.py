"""Bounded in-process cache. Always verify the current sanitized content."""
import hashlib
from collections import OrderedDict
from dataclasses import dataclass
from threading import RLock


@dataclass
class Entry:
    digest: bytes
    blocks: tuple
    cost: int
    scan: object
    scores: tuple = ()
    score_key: bytes = b""


class BlockCache:
    def __init__(self, budget=64*1024*1024):
        self.budget = budget
        self.bytes = 0
        self.rows = OrderedDict()
        self.lock = RLock()

    def _entry(self, root, name, data, lines, builder, scan):
        key = (str(root), name, builder, scan is not None)
        digest = hashlib.sha256(data).digest()
        with self.lock:
            old = self.rows.pop(key, None)
            if old:
                if old.digest == digest:
                    old.scan = scan
                    self.rows[key] = old
                    return old, True
                self.bytes -= old.cost
            blocks = tuple((doc, doc[3].casefold()) for doc in builder(name, lines))
            # Include space for one query's block scores and top 20 line offsets.
            cost = 512 + sum(512 + 4*(sum(len(x) for x in doc if isinstance(x, str))
                                      + len(lower)) for doc, lower in blocks)
            if scan is not None:
                cost += 3200 + 40*len(blocks)
            entry = Entry(digest, blocks, cost, scan)
            if cost <= self.budget:
                while self.rows and self.bytes + cost > self.budget:
                    # Do not let a sequential scan evict its own working set.
                    # Old entries from previous scans remain replaceable.
                    if scan is not None and next(iter(self.rows.values())).scan is scan:
                        return entry, False
                    _, victim = self.rows.popitem(last=False)
                    self.bytes -= victim.cost
                self.rows[key] = entry
                self.bytes += cost
            return entry, False

    def get(self, root, name, data, lines, builder):
        entry, hit = self._entry(root, name, data, lines, builder, None)
        return entry.blocks, hit

    def scored(self, root, name, data, lines, builder, scan, score_key, compute):
        entry, hit = self._entry(root, name, data, lines, builder, scan)
        with self.lock:
            if entry.score_key == score_key and entry.scores:
                return entry.blocks, entry.scores, hit, True
        scores = compute(entry.blocks)
        with self.lock:
            entry.score_key, entry.scores = score_key, scores
        return entry.blocks, scores, hit, False

    def clear(self):
        with self.lock:
            self.rows.clear()
            self.bytes = 0


CACHE = BlockCache()
