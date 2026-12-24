import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import candidate_index
import server


class SearchBudget(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.paths = []
        self.cache = candidate_index.BlockCache()

        def sources(root, stats):
            stats["mode"] = "git"
            return self.paths

        def rank(root, docs, query, engine, stats):
            return [(i, 0, name, start, chunk)
                    for i, (name, start, chunk, _) in enumerate(docs)]

        for mock in (patch.object(candidate_index, "CACHE", self.cache),
                     patch.object(server, "sources", sources),
                     patch.object(server.semantic, "rank", rank),
                     patch.object(server.reranker.RANKER, "order",
                                  lambda ranked, docs, query: ranked[:2])):
            mock.start()
            self.addCleanup(mock.stop)

    def add(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        self.paths.append(Path(name))

    def search(self, query, budget=12000):
        meta = {}
        output = server.search(self.root, query, budget, meta, "rerank")
        self.assertLessEqual(len(output), budget)
        self.assertEqual(meta["errors"], 0)
        return output, meta

    def test_scan_over_capacity(self):
        self.cache.budget = 15000
        for i in range(12):
            self.add(f"part{i}.py", "alpha = 123")
        first, _ = self.search("alpha")
        for _ in range(3):
            output, meta = self.search("alpha")
            self.assertEqual(output, first)
            self.assertGreater(meta["index_hits"], 0)
            self.assertGreater(meta["index_misses"], 0)
            self.assertLessEqual(self.cache.bytes, self.cache.budget)

    def test_many_files(self):
        for i in range(20):
            self.add(f"unit{i}.md", ("example " * 18 + "\n") * 10)
        query = "Review " + " ".join(map(str, self.paths))
        for suffix in ("", " more" * 400):
            output, meta = self.search(query + suffix)
            self.assertEqual(meta["explicit_output_files"], len(self.paths))
            self.assertEqual(meta["explicit_missing_refs"], 0)
            for path in self.paths:
                self.assertIn(f"{path}:1-", output)
            self.assertIn("example", output)

    def test_scoring_invalidation(self):
        self.add("data.md", "alpha\n" * 10 + "\n"*3 + "beta\n" * 10)
        self.search("alpha")
        self.assertEqual(self.search("alpha")[1]["score_hits"], 1)
        _, meta = self.search("beta")
        self.assertEqual((meta["index_hits"], meta["score_hits"]), (1, 0))
        with patch.object(server.semantic, "rank", side_effect=TimeoutError):
            output, meta = self.search("beta")
            self.assertEqual(meta["score_hits"], 1)
            self.assertIn("beta", output)
            self.assertNotIn("alpha", output)
        (self.root/"data.md").write_text("changed", encoding="utf-8")
        output, meta = self.search("beta")
        self.assertEqual((meta["index_hits"], meta["score_hits"]), (0, 0))
        self.assertIn("changed", output)

    def test_partial_budget_and_ranges(self):
        for i in range(24):
            self.add(f"part{i}.md", "\n" + ("x"*150 + "\n")*9)
        query = "Review " + " ".join(map(str, self.paths))
        output, meta = self.search(query, 1000)
        self.assertGreater(meta["explicit_output_files"], 1)
        self.assertGreater(meta["explicit_missing_refs"], 0)
        self.assertEqual(meta["explicit_output_files"] + meta["explicit_missing_refs"], 24)
        for chunk in meta["chunks"]:
            self.assertIn(":2-2\n2: xxx", chunk)
            self.assertIn(chunk, output)

    def test_repeated_basename_does_not_crowd_out_other_refs(self):
        for i in range(70):
            self.add(f"folder{i}/common.md", "content" * 20)
        self.add("other.md", "content" * 20)
        with patch.object(server.semantic, "LIMIT", 4), patch.object(
                server.reranker.RANKER, "order", side_effect=TimeoutError):
            output, meta = self.search("common.md other.md", 1000)
        self.assertEqual(meta["explicit_missing_refs"], 0)
        self.assertIn("other.md:", output)
        self.assertIn("common.md:", output)
        self.assertIn("fallback=rank_TimeoutError", output)

    def test_session_reports(self):
        import retrieval_session
        import token_session
        self.add("example.md", "hidden text")
        query = "Review example.md absent.md"
        with patch.object(server, "model_control"), patch.object(
                token_session, "count", side_effect=len), patch.object(
                token_session, "baseline", return_value=([], {})):
            reports = [retrieval_session.run(self.root, [query], ["rerank"], 2, 1000),
                       token_session.run(self.root, query, 2, 1000)]
        for report in reports:
            row = report["requests"][1]
            self.assertEqual(row["explicit_coverage_pct"], 50)
            self.assertEqual(row["explicit_unmatched_refs"], 1)
            self.assertEqual(row["explicit_covered_refs"], 1)
            self.assertEqual(row["score_hits"], 1)
            self.assertFalse(report["quality_verified"])
            self.assertNotIn("example.md", str(report))
            self.assertNotIn("hidden text", str(report))
        self.assertIsNone(server.query_plan.coverage({})["explicit_coverage_pct"])

    def test_reference_limit_is_visible(self):
        self.add("data.md", "data")
        _, meta = self.search("data.md " + " ".join(f"doc{i}.md" for i in range(64)))
        metrics = server.query_plan.coverage(meta)
        self.assertTrue(metrics["explicit_refs_limited"])
        self.assertEqual(metrics["explicit_requested_refs"], 64)
        self.assertEqual(metrics["explicit_missing_refs"], 63)
