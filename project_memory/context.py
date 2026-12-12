"""Versioned recovery checkpoints for the active tutoring session."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from typing import Any, Literal, NotRequired, TypedDict

from .store import _text


STEP_STATUSES = ("pending", "explained", "assisted_correct", "independent_correct", "blocked")
SOURCE_TYPES = ("book", "screenshot", "custom", "note")


class StepCheckpoint(TypedDict):
    step: str
    status: Literal["pending", "explained", "assisted_correct", "independent_correct", "blocked"]
    note: NotRequired[str]
    missing_links: NotRequired[list[str]]


class ActiveProblem(TypedDict):
    problem_id: str
    canonical_statement: str
    source_type: Literal["book", "screenshot", "custom", "note"]
    source_ref: str
    knowledge_id: NotRequired[str]
    step_checkpoints: NotRequired[list[StepCheckpoint]]


class SideExample(TypedDict):
    example_id: str
    statement: str
    purpose: str
    return_to_problem_id: NotRequired[str]


class SessionContext(TypedDict):
    status: Literal["active", "paused", "finished"]
    goal: str
    source: str
    current_step: str
    confirmed: str
    unresolved: str
    next_action: str
    active_problem: NotRequired[ActiveProblem | None]
    side_example: NotRequired[SideExample | None]
    presentation_prefs: NotRequired[dict[str, Any]]
    used_materials: NotRequired[list[dict[str, Any]]]


def _clean_active_problem(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("active_problem 必须是对象或 null")
    source_type = raw.get("source_type")
    if source_type not in SOURCE_TYPES:
        raise ValueError("active_problem.source_type 无效")
    cleaned: dict[str, Any] = {
        "problem_id": _text(raw["problem_id"], "problem_id", 120),
        "canonical_statement": _text(raw["canonical_statement"], "canonical_statement", 2000),
        "source_type": source_type,
        "source_ref": _text(raw["source_ref"], "source_ref", 400),
    }
    if raw.get("knowledge_id") is not None:
        cleaned["knowledge_id"] = _text(raw["knowledge_id"], "knowledge_id", 80)
    if "step_checkpoints" in raw and raw["step_checkpoints"] is not None:
        steps = raw["step_checkpoints"]
        if not isinstance(steps, list) or len(steps) > 30:
            raise ValueError("step_checkpoints 必须是最多 30 项的列表")
        cleaned_steps = []
        for item in steps:
            if not isinstance(item, dict) or item.get("status") not in STEP_STATUSES:
                raise ValueError("step_checkpoints 项格式或状态无效")
            entry: dict[str, Any] = {
                "step": _text(item["step"], "step", 200),
                "status": item["status"],
            }
            if item.get("note") is not None:
                entry["note"] = _text(item["note"], "note", 600)
            if item.get("missing_links") is not None:
                links = item["missing_links"]
                if not isinstance(links, list) or len(links) > 15:
                    raise ValueError("missing_links 必须是最多 15 项的列表")
                entry["missing_links"] = [_text(s, "missing_link", 200) for s in links]
            cleaned_steps.append(entry)
        cleaned["step_checkpoints"] = cleaned_steps
    return cleaned


def _clean_side_example(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("side_example 必须是对象或 null")
    cleaned: dict[str, Any] = {
        "example_id": _text(raw["example_id"], "example_id", 120),
        "statement": _text(raw["statement"], "statement", 1200),
        "purpose": _text(raw["purpose"], "purpose", 400),
    }
    if raw.get("return_to_problem_id") is not None:
        cleaned["return_to_problem_id"] = _text(raw["return_to_problem_id"], "return_to_problem_id", 120)
    return cleaned


def _clean_presentation_prefs(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or len(raw) > 20:
        raise ValueError("presentation_prefs 必须是最多 20 项的对象")
    cleaned: dict[str, Any] = {}
    for k, v in raw.items():
        key = _text(str(k), "presentation_pref_key", 80)
        if isinstance(v, (bool, int, float)):
            cleaned[key] = v
        elif isinstance(v, str):
            cleaned[key] = _text(v, key, 200)
        else:
            raise ValueError(f"presentation_prefs[{key}] 仅支持布尔、数值或字符串")
    return cleaned


def latest(db):
    row = db.execute("""SELECT revision,saved_at,payload FROM session_context
                       ORDER BY revision DESC LIMIT 1""").fetchone()
    if row is None:
        return {"status": "empty", "revision": 0, "saved_at": None, "context": None}
    return {"status": "loaded", "revision": row[0], "saved_at": row[1],
            "context": json.loads(row[2])}


def build_resume_directive(session: dict[str, Any], progress: dict[str, Any],
                           default_prefs: dict[str, Any] | None = None) -> dict[str, Any]:
    """Deterministic authority resolver so the model never guesses between session_context and checkpoints."""
    prefs = dict(default_prefs or {})
    ctx = session.get("context") if session.get("status") == "loaded" else None
    if isinstance(ctx, dict) and isinstance(ctx.get("presentation_prefs"), dict):
        prefs.update(ctx["presentation_prefs"])

    if isinstance(ctx, dict) and ctx.get("status") in ("active", "paused"):
        active_problem = ctx.get("active_problem")
        side_example = ctx.get("side_example")
        blocked_steps = []
        if isinstance(active_problem, dict):
            for step in active_problem.get("step_checkpoints", ()):
                if step.get("status") == "blocked":
                    blocked_steps.append(step)
        return {
            "authority": "session_context",
            "mode": "resume_active_problem" if active_problem else "resume_session",
            "active_problem": active_problem,
            "side_example": side_example,
            "blocked_steps": blocked_steps,
            "next_action": ctx.get("next_action"),
            "presentation_prefs": prefs,
            "superseded_progress_next_topic": progress.get("status") == "loaded",
        }

    if progress.get("status") == "loaded":
        return {
            "authority": "progress",
            "mode": "start_next_topic",
            "active_problem": None,
            "side_example": None,
            "blocked_steps": [],
            "next_action": progress["progress"]["next_topic"],
            "presentation_prefs": prefs,
            "superseded_progress_next_topic": False,
        }

    return {
        "authority": "none",
        "mode": "fresh_start",
        "active_problem": None,
        "side_example": None,
        "blocked_steps": [],
        "next_action": None,
        "presentation_prefs": prefs,
        "superseded_progress_next_topic": False,
    }


class ContextStore:
    def __init__(self, learning):
        self.learning = learning

    def save(self, save_id: str, expected_revision: int, context: SessionContext):
        save_id = _text(save_id, "上下文保存标识", 120)
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError("无效上下文版本")
        status = context["status"]
        if status not in ("active", "paused", "finished"):
            raise ValueError("无效学习状态")
        values: dict[str, Any] = {"status": status}
        for key in ("goal", "source", "current_step", "confirmed", "unresolved", "next_action"):
            values[key] = _text(context[key], key, 1200)
        if "active_problem" in context:
            values["active_problem"] = _clean_active_problem(context["active_problem"])
        if "side_example" in context:
            side = _clean_side_example(context["side_example"])
            if side is not None and values.get("active_problem") and "return_to_problem_id" not in side:
                side["return_to_problem_id"] = values["active_problem"]["problem_id"]
            values["side_example"] = side
        if "presentation_prefs" in context and context["presentation_prefs"] is not None:
            values["presentation_prefs"] = _clean_presentation_prefs(context["presentation_prefs"])
        payload = json.dumps(values, ensure_ascii=False, sort_keys=True)
        self.learning.initialize()
        with closing(sqlite3.connect(self.learning.store.database)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT revision,saved_at,payload FROM session_context WHERE save_id=?",
                               (save_id,)).fetchone()
            if prior:
                if prior[2] != payload:
                    return {"status": "idempotency_conflict", "revision": prior[0]}
                return {"status": "already_saved", "revision": prior[0], "saved_at": prior[1]}
            revision = latest(db)["revision"]
            if revision != expected_revision:
                return {"status": "revision_conflict", "revision": revision}
            saved_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            db.execute("INSERT INTO session_context VALUES (?,?,?,?)",
                       (revision + 1, save_id, saved_at, payload))
            return {"status": "saved", "revision": revision + 1, "saved_at": saved_at}
