import unittest
from query_plan import neural_query

class QueryPlan(unittest.TestCase):
    def test_short(self):
        self.assertEqual(neural_query("hello"),"hello")
    def test_long(self):
        q="goal"+"a"*2000+"middle"+"b"*2000+"acceptance"
        result=neural_query(q)
        self.assertLessEqual(len(result),1536)
        for word in ("goal","middle","acceptance"):
            self.assertIn(word,result)
