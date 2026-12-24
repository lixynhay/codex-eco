import unittest
from query_plan import file_references, matches_file

class ExplicitPaths(unittest.TestCase):
    def test_references(self):
        refs=file_references("Review src/widget.py, settings.json and Dockerfile.")
        self.assertEqual(refs,("src/widget.py","settings.json","dockerfile"))
        self.assertTrue(matches_file("src/widget.py",refs))
        self.assertFalse(matches_file("other/widget.py",refs))
        self.assertTrue(matches_file("config/settings.json",refs))
        self.assertFalse(matches_file("config/old_settings.json",refs))

    def test_bound(self):
        self.assertEqual(len(file_references(" ".join(f"file{i}.py" for i in range(100)))),64)
