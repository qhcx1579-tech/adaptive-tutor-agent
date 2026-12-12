import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from project_memory.learning import LearningStore, today_local
from project_memory.store import ProgressStore


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.progress = ProgressStore(self.root)
        self.learning = LearningStore(self.progress)

    def observation(self, key, outcome, age=0, point="topic_basics"):
        return {"attempt_id": key, "knowledge_id": point,
                "observed_on": (today_local() - timedelta(days=age)).isoformat(),
                "outcome": outcome, "evidence": "测试作答"}

    def point(self):
        return next(p for p in self.learning.profile()["knowledge"]
                    if p["id"] == "topic_basics")

    def test_checkpoint_survives_additive_migration(self):
        self.progress.save(save_id="old", expected_revision=0,
                           topics=[{"name": "旧题", "status": "covered"}],
                           mistakes=[], next_topic="旧起点")
        before = self.progress.load()
        self.learning.initialize()
        self.assertEqual(before, self.progress.load())

    def test_distinct_days_and_regression(self):
        self.learning.record([self.observation("a", "independent_correct", 2),
                              self.observation("b", "independent_correct", 2)])
        self.assertEqual(self.point()["state"], "independent")
        self.learning.record([self.observation("c", "independent_correct", 1)])
        self.assertEqual(self.point()["state"], "stable")
        self.learning.record([self.observation("d", "incorrect")])
        self.assertEqual(self.point()["state"], "needs_review")
        self.assertEqual(self.learning.profile()["recommendations"][0]["id"], "topic_basics")

    def test_retry_and_atomic_conflict(self):
        row = self.observation("a", "assisted_correct")
        self.assertEqual(self.learning.record([row])["inserted"], 1)
        self.assertEqual(self.learning.record([row])["status"], "already_saved")
        with self.assertRaises(ValueError):
            self.learning.record([self.observation("b", "independent_correct"),
                                  self.observation("a", "incorrect")])
        self.assertEqual(len(self.learning.history("topic_basics")), 1)
        self.assertEqual(self.point()["state"], "assisted")

    def test_concurrent_retry(self):
        row = self.observation("a", "independent_correct")
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.learning.record([row]), range(2)))
        self.assertEqual(sum(r["inserted"] for r in results), 1)

    def test_invalid_evidence_does_not_initialize(self):
        with self.assertRaises(ValueError):
            self.learning.record([self.observation("a", "incorrect", point="unknown")])
        self.assertFalse(self.progress.database.exists())
