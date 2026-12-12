"""Course-level configuration so project_memory works across multiple subjects."""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class CourseConfig:
    course_id: str = "example"
    course_name: str = "示例课程"
    materials_dir: str = "学习资料"
    book_file: str | None = "学习资料/题册.md"
    plan_file: str | None = "学习资料/复习计划.md"
    database_file: str = "学习数据/进度.sqlite3"
    skill_name: str = "example-tutor"
    base_skill_archive: str | None = None
    knowledge_file: str | None = None
    default_presentation_prefs: dict[str, Any] = field(default_factory=dict)

    def resolve_optional(self, root: Path, rel: str | None) -> Path | None:
        if not rel:
            return None
        path = (root / rel).resolve()
        if not path.is_relative_to(root.resolve()):
            raise ValueError(f"课程配置路径越界：{rel}")
        return path


def load_course_config(project_root: Path) -> CourseConfig:
    root = project_root.resolve()
    config_path = root / "course.json"
    if not config_path.is_file():
        config_path = root / "course.example.json"
        if not config_path.is_file():
            return CourseConfig()
    data = json.loads(config_path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("course.json 必须是 JSON 对象")
    return CourseConfig(**{key: data[key] for key in CourseConfig.__dataclass_fields__ if key in data})


def load_knowledge_points(project_root: Path) -> tuple[tuple[str, str, tuple[str, ...], str], ...]:
    cfg = load_course_config(project_root)
    path = cfg.resolve_optional(project_root, cfg.knowledge_file)
    if path is None:
        from .knowledge import POINTS
        return POINTS
    if not path.is_file():
        raise ValueError(f"缺少课程知识点文件：{cfg.knowledge_file}")
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, list) or not raw:
        raise ValueError("课程知识点文件必须是非空 JSON 数组")
    points = []
    for item in raw:
        points.append((
            str(item["id"]),
            str(item["name"]),
            tuple(str(p) for p in item.get("prerequisites", ())),
            str(item.get("reference", "")),
        ))
    return tuple(points)
