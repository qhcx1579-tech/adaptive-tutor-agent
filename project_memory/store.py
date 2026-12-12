"""Store versioned learning checkpoints inside a single project."""

import json
import sqlite3
import stat
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, TypedDict

from .course_config import load_course_config


class Topic(TypedDict):
    name: str
    status: Literal["covered", "demonstrated"]


class Mistake(TypedDict):
    topic: str
    detail: str


SCHEMA_VERSION = 1
CREATE_CHECKPOINTS = """
CREATE TABLE checkpoints (
    revision INTEGER PRIMARY KEY CHECK (revision > 0),
    save_id TEXT NOT NULL UNIQUE,
    saved_at TEXT NOT NULL,
    payload TEXT NOT NULL
)
"""
EMPTY_PROGRESS = {"status": "empty", "revision": 0, "saved_at": None, "progress": None}


def _text(value: str, field: str, limit: int) -> str:
    if not isinstance(value, str) or not 0 < len(value.strip()) <= limit:
        raise ValueError(f"{field}必须是 1–{limit} 个字符的文字")
    return value.strip()


def _progress(topics: list[Topic], mistakes: list[Mistake], next_topic: str) -> dict:
    if not 0 < len(topics) <= 200 or len(mistakes) > 100:
        raise ValueError("已学主题需要 1–200 项，错点最多 100 项")
    clean_topics: list[Topic] = []
    names = set()
    for topic in topics:
        name = _text(topic["name"], "主题名称", 200)
        status = topic["status"]
        if status not in ("covered", "demonstrated") or name in names:
            raise ValueError(f"主题状态无效或主题重复：{name}")
        names.add(name)
        clean_topics.append({"name": name, "status": status})
    clean_mistakes: list[Mistake] = [
        {"topic": _text(item["topic"], "错点主题", 200), "detail": _text(item["detail"], "错点说明", 800)}
        for item in mistakes
    ]
    return {
        "topics": clean_topics,
        "mistakes": clean_mistakes,
        "next_topic": _text(next_topic, "下次起点", 300),
    }


class ProgressStore:
    def __init__(self, project_root: Path):
        self.project_root = project_root.resolve(strict=True)
        if not self.project_root.is_dir():
            raise ValueError("项目根路径必须是目录")

    @property
    def database(self) -> Path:
        relative = Path(load_course_config(self.project_root).database_file)
        if (relative.anchor or len(relative.parts) < 2 or relative.parts[0] != "学习数据"
                or ".." in relative.parts or relative.suffix != ".sqlite3"):
            raise ValueError("database_file 必须是学习数据目录下的 .sqlite3 文件")
        path = self.project_root / relative
        for entry in (path, *path.parents[:len(relative.parts) - 1]):
            try:
                entry_info = entry.lstat()
            except FileNotFoundError:
                continue
            attributes = getattr(entry_info, "st_file_attributes", 0)
            if stat.S_ISLNK(entry_info.st_mode) or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("进度路径必须是项目内的普通文件路径")
        return path

    @staticmethod
    def _has_schema(connection: sqlite3.Connection) -> bool:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version == SCHEMA_VERSION:
            return True
        if version == 0 and connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE name NOT GLOB 'sqlite_*' LIMIT 1"
        ).fetchone() is None:
            return False
        raise ValueError("进度数据库的格式与当前模块不兼容")

    def load(self) -> dict:
        path = self.database
        if not path.exists():
            return EMPTY_PROGRESS.copy()
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
            # A read transaction keeps the schema check and checkout on the same snapshot.
            connection.execute("BEGIN")
            if not self._has_schema(connection):
                return EMPTY_PROGRESS.copy()
            row = connection.execute(
                "SELECT revision, saved_at, payload FROM checkpoints ORDER BY revision DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return EMPTY_PROGRESS.copy()
        revision, saved_at, payload = row
        return {
            "status": "loaded", "revision": revision, "saved_at": saved_at,
            "progress": json.loads(payload),
        }

    def save(
        self,
        *,
        save_id: str,
        expected_revision: int,
        topics: list[Topic],
        mistakes: list[Mistake],
        next_topic: str,
    ) -> dict:
        save_id = _text(save_id, "保存标识", 120)
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError("读取到的版本必须是非负整数")
        progress = _progress(topics, mistakes, next_topic)
        payload = json.dumps(progress, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        path = self.database
        if expected_revision != 0 and not path.exists():
            return {"status": "revision_conflict", "revision": 0}
        path.parent.mkdir(parents=True, exist_ok=True)
        path = self.database
        with closing(sqlite3.connect(path)) as connection, connection:
            # Serialize writers so the revision check and insert happen as a unit.
            connection.execute("BEGIN IMMEDIATE")
            if not self._has_schema(connection):
                if expected_revision != 0:
                    return {"status": "revision_conflict", "revision": 0}
                connection.execute(CREATE_CHECKPOINTS)
                connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

            prior = connection.execute(
                "SELECT revision, saved_at, payload FROM checkpoints WHERE save_id = ?",
                (save_id,),
            ).fetchone()
            if prior is not None:
                revision, saved_at, prior_payload = prior
                if payload != prior_payload:
                    return {"status": "idempotency_conflict", "revision": revision, "save_id": save_id}
                return self._receipt("already_saved", save_id, revision, saved_at)

            revision = connection.execute(
                "SELECT COALESCE(MAX(revision), 0) FROM checkpoints"
            ).fetchone()[0]
            if revision != expected_revision:
                return {"status": "revision_conflict", "revision": revision}

            new_revision = revision + 1
            saved_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            connection.execute(
                "INSERT INTO checkpoints (revision, save_id, saved_at, payload) VALUES (?, ?, ?, ?)",
                (new_revision, save_id, saved_at, payload),
            )
            return self._receipt("saved", save_id, new_revision, saved_at)

    @staticmethod
    def _receipt(status: str, save_id: str, revision: int, saved_at: str) -> dict:
        return {"status": status, "save_id": save_id, "revision": revision, "saved_at": saved_at}
