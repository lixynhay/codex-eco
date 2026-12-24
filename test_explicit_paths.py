import unittest
import os
from query_plan import file_references, matches_file

class ExplicitPaths(unittest.TestCase):
    def test_references(self):
        refs=file_references("Review src/widget.py, settings.json and Dockerfile.")
        self.assertEqual(refs,("src/widget.py","settings.json","dockerfile" if os.name=="nt" else "Dockerfile"))
        self.assertTrue(matches_file("src/widget.py",refs))
        self.assertFalse(matches_file("other/widget.py",refs))
        self.assertTrue(matches_file("config/settings.json",refs))
        self.assertFalse(matches_file("config/old_settings.json",refs))

    def test_bound(self):
        self.assertEqual(len(file_references(" ".join(f"file{i}.py" for i in range(100)))),64)

    def test_compound_and_windows_paths(self):
        refs=file_references(r"Review ./src/component.test.ts and src\module.go and Dockerfile.prod")
        self.assertTrue(matches_file("src/component.test.ts",refs))
        self.assertTrue(matches_file("src/module.go",refs))
        self.assertTrue(matches_file("Dockerfile.prod",refs))
        self.assertFalse(matches_file("other/component.test.ts",refs))

    def test_case(self):
        self.assertEqual(matches_file("module.py",file_references("Module.py")),os.name=="nt")
