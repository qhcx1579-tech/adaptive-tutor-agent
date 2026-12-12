"""Record teaching evidence and prepare reviewable versions outside the lesson loop."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from .versions import Packages, RULES, package_files
from ..store import _text
from ..bkt import MODEL_VERSION
from ..course_config import load_course_config


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def initialize_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS skill_versions (
        version TEXT PRIMARY KEY, base_version TEXT REFERENCES skill_versions(version),
        status TEXT NOT NULL CHECK(status IN ('candidate','active','retired','rejected')),
        validation TEXT NOT NULL, created_at TEXT NOT NULL, decision TEXT)""")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_active_skill ON skill_versions(status) WHERE status='active'")
    db.execute("""CREATE TABLE IF NOT EXISTS teaching_sessions (
        id TEXT PRIMARY KEY, version TEXT NOT NULL REFERENCES skill_versions(version),
        knowledge_id TEXT NOT NULL REFERENCES knowledge_points(id), method TEXT NOT NULL,
        started_at TEXT NOT NULL, ended_at TEXT, before_probability REAL, before_observations INTEGER NOT NULL,
        after_probability REAL, after_observations INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS teaching_feedback (
        id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES teaching_sessions(id),
        category TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('issue','positive')),
        evidence TEXT NOT NULL, recorded_at TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS skill_proposals (
        id INTEGER PRIMARY KEY AUTOINCREMENT, base_version TEXT NOT NULL REFERENCES skill_versions(version),
        category TEXT NOT NULL, evidence_ids TEXT NOT NULL, candidate_version TEXT REFERENCES skill_versions(version),
        created_at TEXT NOT NULL, UNIQUE(base_version,category))""")
    if "teaching_id" not in {row[1] for row in db.execute("PRAGMA table_info(practice_attempts)")}:
        db.execute("ALTER TABLE practice_attempts ADD COLUMN teaching_id TEXT REFERENCES teaching_sessions(id)")


class Evolution:
    def __init__(self, learning):
        self.learning = learning
        self.root = learning.store.project_root
        self.config = load_course_config(self.root)
        self.packages = Packages(learning.store.database.parent / "技能版本", self.config.skill_name)

    def _seed_source(self):
        if self.config.base_skill_archive:
            return self.config.resolve_optional(self.root, self.config.base_skill_archive)
        local = f"{self.config.materials_dir}/教学技能/{self.config.skill_name}"
        source = self.config.resolve_optional(self.root, local)
        if source.is_dir():
            return source
        return self.config.resolve_optional(self.root, f"skills/{self.config.skill_name}")

    def _connect(self):
        db = sqlite3.connect(self.learning.store.database)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @staticmethod
    def _active(db):
        row = db.execute("SELECT * FROM skill_versions WHERE status='active'").fetchone()
        if not row:
            raise ValueError("请先执行项目初始化脚本")
        return row

    def bootstrap(self):
        self.learning.initialize()
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM skill_versions").fetchone():
                version = self.packages.seed(self._seed_source())
                checks = self.packages.validate(version)
                if not checks["passed"]:
                    raise ValueError("初始技能验证失败：" + checks["output"])
                db.execute("INSERT INTO skill_versions VALUES (?,NULL,'active',?,?,?)",
                           (version, json.dumps(checks, ensure_ascii=False), now(), "原项目已验证技能"))
            active = self._active(db)
            version = active["version"]
            base_version = active["base_version"]
        checks = self.packages.validate(version, base_version)
        if not checks["passed"]:
            raise ValueError("正式技能验证失败：" + checks["output"])
        return self._version_info(version)

    def _version_info(self, version):
        path = self.packages.materialize(version)
        return {"version": version, "skill_path": path.relative_to(self.root).as_posix(),
                "archive": self.packages.archive(version).relative_to(self.root).as_posix()}

    def status(self):
        self.learning.initialize()
        with closing(self._connect()) as db:
            active = self._active(db)["version"]
            sessions = [dict(row) for row in db.execute(
                "SELECT * FROM teaching_sessions WHERE ended_at IS NULL ORDER BY started_at")]
            proposals = [dict(row) for row in db.execute("""SELECT p.*,v.status
                FROM skill_proposals p LEFT JOIN skill_versions v ON p.candidate_version=v.version
                WHERE p.base_version=? ORDER BY p.id""", (active,))]
            for proposal in proposals:
                proposal["rule"] = RULES[proposal["category"]]
                proposal["evidence"] = [
                    dict(db.execute("SELECT * FROM teaching_feedback WHERE id=?", (key,)).fetchone())
                    for key in json.loads(proposal["evidence_ids"])
                ]
            versions = [dict(row) for row in db.execute("SELECT * FROM skill_versions ORDER BY rowid DESC")]
        return {"active": self._version_info(active), "open_sessions": sessions, "proposals": proposals,
                "versions": versions}

    def start(self, session_id, knowledge_id, method):
        session_id = _text(session_id, "教学标识", 120)
        method = _text(method, "实际教学方法", 800)
        self.learning.initialize()
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT * FROM teaching_sessions WHERE id=?", (session_id,)).fetchone()
            if prior:
                if (prior["knowledge_id"], prior["method"]) != (knowledge_id, method):
                    raise ValueError("教学标识内容冲突")
                return {"status": "already_saved", "session_id": session_id,
                        "ended_at": prior["ended_at"], **self._version_info(prior["version"])}
            if db.execute("SELECT 1 FROM teaching_sessions WHERE ended_at IS NULL").fetchone():
                raise ValueError("已有未结束教学活动，请恢复或先结束它")
            active = self._active(db)["version"]
            info = self._version_info(active)
            point = db.execute("""SELECT probability,observations FROM bkt_mastery
                WHERE knowledge_id=? AND model_version=?""",
                (knowledge_id, MODEL_VERSION)).fetchone()
            if not point:
                raise ValueError("未知知识点")
            db.execute("""INSERT INTO teaching_sessions
                (id,version,knowledge_id,method,started_at,before_probability,before_observations)
                VALUES (?,?,?,?,?,?,?)""", (session_id, active, knowledge_id, method, now(), *point))
        return {"status": "saved", "session_id": session_id, **info}

    def feedback(self, feedback_id, session_id, category, kind, evidence):
        feedback_id = _text(feedback_id, "反馈标识", 120)
        evidence = _text(evidence, "实际反馈", 1200)
        if category not in RULES or kind not in ("issue", "positive"):
            raise ValueError("未知反馈类型")
        self.learning.initialize()
        values = (feedback_id, session_id, category, kind, evidence)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT id,session_id,category,kind,evidence FROM teaching_feedback WHERE id=?",
                               (feedback_id,)).fetchone()
            if prior:
                if tuple(prior) != values:
                    raise ValueError("反馈标识内容冲突")
                return {"status": "already_saved"}
            session = db.execute("SELECT ended_at FROM teaching_sessions WHERE id=?", (session_id,)).fetchone()
            if session is None or session[0] is not None:
                raise ValueError("反馈必须关联未结束的教学活动")
            db.execute("INSERT INTO teaching_feedback VALUES (?,?,?,?,?,?)", (*values, now()))
        return {"status": "saved"}

    def finish(self, session_id):
        self.learning.initialize()
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            session = db.execute("SELECT * FROM teaching_sessions WHERE id=?", (session_id,)).fetchone()
            if not session:
                raise ValueError("未知教学活动")
            if session["ended_at"]:
                return {"status": "already_saved"}
            point = db.execute("""SELECT probability,observations FROM bkt_mastery
                WHERE knowledge_id=? AND model_version=?""",
                (session["knowledge_id"], MODEL_VERSION)).fetchone()
            db.execute("""UPDATE teaching_sessions SET ended_at=?,after_probability=?,after_observations=?
                WHERE id=?""", (now(), *point, session_id))
            counts = dict(db.execute("""SELECT outcome,count(*) FROM practice_attempts
                WHERE teaching_id=? GROUP BY outcome""", (session_id,)).fetchall())
        return {"status": "saved", "linked_attempts": counts,
                "before_observations": session["before_observations"], "after_observations": point[1],
                "before_probability": session["before_probability"],
                "after_probability": point[0]}

    def evaluate(self):
        """Generate candidates only from explicit negative feedback in finished sessions."""
        self.learning.initialize()
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM teaching_sessions WHERE ended_at IS NULL").fetchone():
                raise ValueError("收课之后才能评估技能迭代")
            active = self._active(db)["version"]
            content = package_files(self.packages.archive(active), self.config.skill_name)[self.packages.instructions].decode("utf-8")
            rows = db.execute("""SELECT f.id,f.category,f.evidence,s.id AS session_id,s.method,
                s.before_probability,s.after_probability,s.before_observations,s.after_observations
                FROM teaching_feedback f JOIN teaching_sessions s ON s.id=f.session_id
                WHERE s.ended_at IS NOT NULL AND f.kind='issue' ORDER BY f.rowid""")
            groups = {}
            for row in rows:
                evidence = dict(row)
                evidence["linked_attempts"] = dict(db.execute("""SELECT outcome,count(*)
                    FROM practice_attempts WHERE teaching_id=? GROUP BY outcome""",
                    (row["session_id"],)).fetchall())
                groups.setdefault(row["category"], []).append(evidence)
            pending = db.execute("""SELECT DISTINCT v.version FROM skill_proposals p
                JOIN skill_versions v ON p.candidate_version=v.version
                WHERE p.base_version=? AND v.status='candidate'""", (active,)).fetchall()
            if pending:
                return {"candidates": [], "pending": [self._version_info(row[0]) for row in pending]}
            selected = {}
            for category, evidence in groups.items():
                if f"<!-- feedback:{category} -->" in content:
                    continue
                prior = db.execute("SELECT * FROM skill_proposals WHERE base_version=? AND category=?",
                                   (active, category)).fetchone()
                if prior:
                    continue
                selected[category] = evidence
            if not selected:
                return {"candidates": []}
            candidate = self.packages.candidate(active, selected)
            validation = self.packages.validate(candidate, active)
            db.execute("INSERT OR IGNORE INTO skill_versions VALUES (?,?,?,?,?,NULL)",
                       (candidate, active, "candidate" if validation["passed"] else "rejected",
                        json.dumps(validation, ensure_ascii=False), now()))
            for category, evidence in selected.items():
                db.execute("""INSERT INTO skill_proposals(base_version,category,evidence_ids,candidate_version,created_at)
                    VALUES (?,?,?,?,?)""", (active, category, json.dumps([e["id"] for e in evidence]), candidate, now()))
        return {"candidates": [{"changes": [{"category": category, "rule": RULES[category], "evidence": evidence}
                                             for category, evidence in selected.items()],
                                "validation": validation, **self._version_info(candidate)}]}

    def activate(self, version, expected_active, decision):
        """Explicit user-approved publication or rollback."""
        decision = _text(decision, "用户确认依据", 1000)
        self.learning.initialize()
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            active = self._active(db)["version"]
            if active == version:
                return {"status": "already_saved", **self._version_info(version)}
            if active != expected_active:
                return {"status": "revision_conflict", "active": active}
            if db.execute("SELECT 1 FROM teaching_sessions WHERE ended_at IS NULL").fetchone():
                raise ValueError("学习期间不能切换技能版本")
            target = db.execute("SELECT * FROM skill_versions WHERE version=?", (version,)).fetchone()
            if not target or target["status"] not in ("candidate", "retired"):
                raise ValueError("目标技能版本不可发布")
            if target["status"] == "candidate" and target["base_version"] != active:
                raise ValueError("候选版本基于旧技能，须重新评估")
            checks = self.packages.validate(version, target["base_version"])
            if not checks["passed"]:
                raise ValueError("技能验证未通过")
            db.execute("UPDATE skill_versions SET status='retired' WHERE version=?", (active,))
            db.execute("UPDATE skill_versions SET status='active',decision=? WHERE version=?", (decision, version))
        return {"status": "saved", **self._version_info(version)}
