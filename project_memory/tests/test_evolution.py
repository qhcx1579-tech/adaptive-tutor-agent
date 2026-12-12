import shutil
import json
import sqlite3
import unittest
from unittest.mock import patch
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from project_memory.learning import LearningStore, today_local
from project_memory.skill_evolution.evolution import Evolution
from project_memory.store import ProgressStore


class EvolutionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        source = Path(__file__).resolve().parents[2] / "skills" / "example-tutor"
        shutil.copytree(source, self.root / "skills" / source.name)
        self.store = ProgressStore(self.root)
        self.learning = LearningStore(self.store)
        self.evolution = Evolution(self.learning)
        self.base = self.evolution.bootstrap()["version"]

    def start(self):
        return self.evolution.start("lesson", "topic_core", "分步示范")

    def test_candidate_publish_and_rollback(self):
        self.assertEqual(self.start()["version"], self.base)
        self.assertEqual(self.start()["status"], "already_saved")
        self.evolution.feedback("f1", "lesson", "symbol_source", "issue", "测试：数字来源混淆")
        self.evolution.feedback("f2", "lesson", "density", "issue", "测试：文字过密")
        row = {"attempt_id": "a", "knowledge_id": "topic_core", "observed_on": today_local().isoformat(),
               "outcome": "independent_correct", "evidence": "测试", "teaching_id": "lesson"}
        self.learning.record([row])
        with self.assertRaises(ValueError):
            self.evolution.evaluate()
        summary = self.evolution.finish("lesson")
        self.assertEqual(summary["linked_attempts"], {"independent_correct": 1})
        self.assertEqual(summary["after_observations"], 1)
        candidate = self.evolution.evaluate()["candidates"][0]
        version = candidate["version"]
        self.assertTrue(candidate["validation"]["passed"])
        self.assertEqual(len(candidate["changes"]), 2)
        self.assertEqual(self.evolution.status()["active"]["version"], self.base)
        self.assertEqual(self.evolution.evaluate()["pending"][0]["version"], version)
        self.assertEqual(self.evolution.activate(version, "stale", "测试同意")["status"], "revision_conflict")
        self.evolution.start("lesson2", "topic_core", "继续")
        with self.assertRaises(ValueError):
            self.evolution.activate(version, self.base, "测试同意")
        self.evolution.finish("lesson2")
        self.assertEqual(self.evolution.activate(version, self.base, "测试同意")["status"], "saved")
        self.assertFalse(self.evolution.evaluate()["candidates"])
        self.assertEqual(self.evolution.activate(self.base, version, "测试回滚")["status"], "saved")
        self.assertEqual(self.evolution.status()["active"]["version"], self.base)
        self.assertEqual(self.learning.record([row])["status"], "already_saved")
        with closing(sqlite3.connect(self.store.database)) as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_positive_feedback_does_not_generate_candidate(self):
        self.start()
        self.evolution.feedback("f", "lesson", "density", "positive", "测试：清楚")
        self.evolution.finish("lesson")
        self.assertEqual(self.evolution.evaluate(), {"candidates": []})

    def test_unlinked_or_finished_attempt(self):
        self.start()
        row = {"attempt_id": "a", "knowledge_id": "topic_core", "observed_on": today_local().isoformat(),
               "outcome": "independent_correct", "evidence": "测试", "teaching_id": "missing"}
        with self.assertRaises(ValueError):
            self.learning.record([row])
        self.evolution.finish("lesson")
        row["teaching_id"] = "lesson"
        with self.assertRaises(ValueError):
            self.learning.record([row])
        self.assertFalse(self.learning.history("topic_core"))

    def test_snapshot_tampering_is_detected(self):
        path = self.evolution.packages.materialize(self.base) / "SKILL.md"
        path.write_text("changed", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.evolution.status()

    def test_validation_with_safe_path(self):
        with patch.dict("os.environ", {"PYTHONSAFEPATH": "1"}):
            self.assertTrue(self.evolution.packages.validate(self.base)["passed"])

    def test_custom_course_initializes_separate_state_and_skill(self):
        config = {
            "skill_name": "language-tutor",
            "database_file": "学习数据/language/进度.sqlite3",
        }
        (self.root / "course.json").write_text(json.dumps(config), encoding="utf-8")
        source = self.root / "skills" / "example-tutor"
        custom = self.root / "学习资料" / "教学技能" / "language-tutor"
        shutil.copytree(source, custom)
        instructions = custom / "SKILL.md"
        instructions.write_text(
            instructions.read_text(encoding="utf-8").replace("name: example-tutor", "name: language-tutor"),
            encoding="utf-8",
        )
        evolution = Evolution(LearningStore(ProgressStore(self.root)))
        active = evolution.bootstrap()
        self.assertTrue(active["skill_path"].startswith("学习数据/language/技能版本/"))
        self.assertTrue(active["skill_path"].endswith("/language-tutor"))
        self.assertNotEqual(active["version"], self.base)
        self.assertTrue((self.root / "学习数据" / "进度.sqlite3").exists())
        self.assertEqual(evolution.start("custom-lesson", "topic_basics", "分步练习")["version"], active["version"])
        evolution.feedback("custom-feedback", "custom-lesson", "density", "issue", "步骤需要拆开")
        evolution.finish("custom-lesson")
        self.assertTrue(evolution.evaluate()["candidates"][0]["validation"]["passed"])
