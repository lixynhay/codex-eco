import unittest
from candidate_index import BlockCache

def build(name,lines):
    yield name,0,"\n".join(lines),"\n".join(lines)

class CandidateIndex(unittest.TestCase):
    def test_content_change(self):
        cache=BlockCache()
        a,hit=cache.get("root","a.py",b"old",["old"],build)
        self.assertFalse(hit)
        self.assertTrue(cache.get("root","a.py",b"old",["old"],build)[1])
        b,hit=cache.get("root","a.py",b"new",["new"],build)
        self.assertFalse(hit)
        self.assertNotEqual(a,b)

    def test_isolation(self):
        cache=BlockCache()
        cache.get("one","a.py",b"x",["x"],build)
        self.assertFalse(cache.get("two","a.py",b"x",["x"],build)[1])
        self.assertFalse(cache.get("one","a.py",b"x",["x"],lambda n,l:build(n,l))[1])

    def test_eviction(self):
        cache=BlockCache(1500)
        cache.get("root","a.py",b"x",["x"],build)
        cache.get("root","b.py",b"x",["x"],build)
        self.assertLessEqual(cache.bytes,cache.budget)
        self.assertFalse(cache.get("root","a.py",b"x",["x"],build)[1])
        cache.clear()
        self.assertEqual(cache.bytes,0)
        self.assertFalse(cache.rows)

    def test_oversized(self):
        cache=BlockCache(1)
        self.assertFalse(cache.get("root","a.py",b"x",["x"],build)[1])
        self.assertFalse(cache.rows)
