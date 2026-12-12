import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from project_memory.store import ProgressStore


class ProgressStoreTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(TemporaryDirectory())
        self.root = Path(temporary)
        self.store = ProgressStore(self.root)

    @staticmethod
    def save(store, save_id, revision, next_topic="核心方法"):
        return store.save(
            save_id=save_id,
            expected_revision=revision,
            topics=[{"name": "基础概念", "status": "covered"}],
            mistakes=[],
            next_topic=next_topic,
        )

    def test_first_write_and_project_isolation(self):
        self.assertEqual(self.store.load()["status"], "empty")
        self.assertFalse(self.store.database.parent.exists())
        self.assertEqual(self.save(self.store, "lesson", 0)["status"], "saved")
        self.assertEqual(self.store.load()["progress"]["next_topic"], "核心方法")
        other_root = self.root / "另一个项目"
        other_root.mkdir()
        another = ProgressStore(other_root)
        self.assertEqual(another.load()["status"], "empty")
        self.assertEqual(self.save(another, "lesson", 0, "其他主题")["status"], "saved")
        self.assertEqual(self.store.load()["progress"]["next_topic"], "核心方法")
        self.assertEqual(another.load()["progress"]["next_topic"], "其他主题")

    def test_retry_returns_the_original_receipt(self):
        first = self.save(self.store, "lesson", 0)
        self.save(self.store, "later", 1, "综合应用")
        retry = self.save(self.store, "lesson", 0)
        self.assertEqual(retry, {**first, "status": "already_saved"})
        self.assertEqual(self.save(self.store, "lesson", 2, "不同内容")["status"], "idempotency_conflict")
        self.assertEqual(self.store.load()["revision"], 2)

    def test_simultaneous_saves_cannot_overwrite_each_other(self):
        barrier = Barrier(2)

        def write(save_id):
            barrier.wait(timeout=5)
            return self.save(ProgressStore(self.root), save_id, 0)["status"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(write, ["chat-one", "chat-two"]))
        self.assertCountEqual(statuses, ["saved", "revision_conflict"])
        self.assertEqual(self.store.load()["revision"], 1)

    def test_invalid_input_does_not_create_a_database(self):
        with self.assertRaises(ValueError):
            self.save(self.store, "lesson", 0, " ")
        self.assertFalse(self.store.database.exists())

    def test_stale_version_does_not_initialize_an_empty_project(self):
        self.assertEqual(self.save(self.store, "lesson", 1), {"status": "revision_conflict", "revision": 0})
        self.assertFalse(self.store.database.exists())
