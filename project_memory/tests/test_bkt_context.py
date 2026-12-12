import sqlite3
import unittest
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from project_memory.bkt import DEFAULT, Parameters, replay, update
from project_memory.context import ContextStore
from project_memory.learning import LearningStore, today_local
from project_memory.store import ProgressStore


class BKTContextTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = ProgressStore(self.root)
        self.learning = LearningStore(self.store)
        self.context = ContextStore(self.learning)

    def observation(self, key, outcome, age=0, **extra):
        return {"attempt_id": key, "knowledge_id": "topic_basics",
                "observed_on": (today_local() - timedelta(days=age)).isoformat(),
                "outcome": outcome, "evidence": "测试证据", **extra}

    def point(self):
        return next(p for p in self.learning.profile()["knowledge"] if p["id"] == "topic_basics")

    def test_formula_and_parameter_checks(self):
        self.assertAlmostEqual(update(.3, True), .3*.9/(.3*.9+.7*.2)*.9+.1)
        self.assertAlmostEqual(update(.3, False), .3*.1/(.3*.1+.7*.8)*.9+.1)
        self.assertEqual(replay([None]), {"probability": None, "observations": 0})
        with self.assertRaises(ValueError):
            Parameters(guess=.9, slip=.2)

    def test_only_confirmed_independent_observations(self):
        rows = [self.observation("a", "explained"), self.observation("b", "assisted_correct"),
                self.observation("c", "incorrect"), self.observation("d", "independent_correct"),
                self.observation("e", "incorrect", independent=True)]
        self.learning.record(rows)
        state = self.point()
        self.assertEqual(state["bkt_observations"], 2)
        self.assertAlmostEqual(state["bkt_probability"], update(update(DEFAULT.initial, True), False))
        self.assertEqual(state["state"], "needs_review")
        self.learning.record(rows)
        self.assertEqual(self.point()["bkt_observations"], 2)

    def test_late_observation_replayed_in_order(self):
        self.learning.record([self.observation("later", "independent_correct")])
        self.learning.record([self.observation("earlier", "incorrect", 1, independent=True)])
        self.assertAlmostEqual(self.point()["bkt_probability"],
                               update(update(DEFAULT.initial, False), True))

    def test_old_attempt_migration(self):
        self.learning.record([self.observation("correct", "independent_correct"),
                              self.observation("wrong", "incorrect")])
        with closing(sqlite3.connect(self.store.database)) as db, db:
            db.execute("DROP TABLE bkt_mastery")
            db.execute("DROP TABLE bkt_parameters")
            db.execute("ALTER TABLE practice_attempts DROP COLUMN bkt_observation")
        self.assertEqual(self.point()["bkt_observations"], 1)
        self.assertEqual(len(self.learning.history("topic_basics")), 2)

    def test_context_recovery_and_conflicts(self):
        value = {"status": "paused", "goal": "复习", "source": "示例题册",
                 "current_step": "完整推理", "confirmed": "识别关键词",
                 "unresolved": "比较两个定义", "next_action": "重做"}
        self.assertEqual(self.learning.recovery()["session"]["revision"], 0)
        first = self.context.save("s1", 0, value)
        self.assertEqual(first["status"], "saved")
        self.assertEqual(self.context.save("s1", 0, value)["status"], "already_saved")
        self.assertEqual(self.context.save("s2", 0, value)["status"], "revision_conflict")
        self.assertEqual(self.context.save("s1", 1, {**value, "goal": "其他"})["status"], "idempotency_conflict")
        recovered = LearningStore(ProgressStore(self.root)).recovery()
        self.assertEqual(recovered["session"]["context"], value)
        self.assertEqual(recovered["session"]["revision"], 1)
        self.assertEqual(recovered["progress"]["status"], "empty")
