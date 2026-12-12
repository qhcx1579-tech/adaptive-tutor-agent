"""Create a consistent project copy without carrying a previous machine's configuration."""

import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from .course_config import load_course_config


def export_project(store, destination: Path):
    root = store.project_root
    destination = destination.resolve()
    if destination.exists() or destination == root or root in destination.parents:
        raise ValueError("导出目标必须是项目外尚不存在的目录")
    if not destination.parent.is_dir():
        raise ValueError("导出目标的父目录不存在")
    config = load_course_config(root)
    with tempfile.TemporaryDirectory(prefix=".tutor-export-", dir=destination.parent) as temp:
        stage = Path(temp) / "project"
        stage.mkdir()
        database = stage / store.database.relative_to(root)
        database.parent.mkdir(parents=True)
        with closing(sqlite3.connect(store.database.as_uri() + "?mode=ro", uri=True)) as source, \
                closing(sqlite3.connect(database)) as target:
            source.backup(target)
            if target.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise RuntimeError("导出数据库校验失败")
        paths = ("project_memory", "skills", "runtime", config.materials_dir,
                 store.database.parent / "技能版本", store.database.parent / "备份",
                 "AGENTS.md", "文件说明.md", "README.md", ".gitignore", "setup.ps1",
                 "course.json", "course.example.json", config.book_file, config.plan_file,
                 config.knowledge_file, config.base_skill_archive)
        for entry in paths:
            source = config.resolve_optional(root, entry)
            if source is None or not source.exists():
                continue
            target = stage / source.relative_to(root)
            if target.exists():
                continue
            if source.is_dir():
                shutil.copytree(source, target, ignore=shutil.ignore_patterns(".tmp", "__pycache__", "*.pyc"))
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
        if destination.exists():
            raise FileExistsError(destination)
        stage.rename(destination)
    return str(destination)
