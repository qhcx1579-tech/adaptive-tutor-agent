"""Additive curriculum storage, sharing the checkpoint database."""

import json
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from typing import Literal, NotRequired, TypedDict

from .bkt import DEFAULT, MODEL_VERSION, Parameters, replay
from .context import build_resume_directive, latest
from .course_config import load_course_config, load_knowledge_points
from .mastery import evaluate
from .materials import initialize_schema as initialize_materials
from .scheduler import recommend
from .skill_evolution.evolution import initialize_schema
from .store import CREATE_CHECKPOINTS, SCHEMA_VERSION, ProgressStore, _text


class Attempt(TypedDict):
    attempt_id: str
    knowledge_id: str
    observed_on: str
    outcome: Literal["explained", "incorrect", "assisted_correct", "independent_correct"]
    evidence: str
    independent: NotRequired[bool]
    teaching_id: NotRequired[str]
    problem_id: NotRequired[str]
    problem_role: NotRequired[Literal["main", "side_example"]]
    subskill: NotRequired[str]


def today_local():
    return datetime.now(timezone(timedelta(hours=8))).date()


class LearningStore:
    def __init__(self, store: ProgressStore):
        self.store = store

    def _points(self):
        return load_knowledge_points(self.store.project_root)

    def initialize(self):
        path = self.store.database
        path.parent.mkdir(parents=True, exist_ok=True)
        points = self._points()
        with closing(sqlite3.connect(self.store.database)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            if not self.store._has_schema(db):
                db.execute(CREATE_CHECKPOINTS)
                db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            db.execute("""CREATE TABLE IF NOT EXISTS knowledge_points (
                id TEXT PRIMARY KEY, name TEXT NOT NULL,
                prerequisites TEXT NOT NULL, reference TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS practice_attempts (
                sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                attempt_id TEXT NOT NULL UNIQUE,
                knowledge_id TEXT NOT NULL REFERENCES knowledge_points(id),
                observed_on TEXT NOT NULL, outcome TEXT NOT NULL CHECK(outcome IN
                ('explained','incorrect','assisted_correct','independent_correct')),
                evidence TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS attempts_by_point ON practice_attempts(knowledge_id, observed_on, sequence)")
            db.execute("""CREATE TABLE IF NOT EXISTS student_mastery (
                knowledge_id TEXT PRIMARY KEY REFERENCES knowledge_points(id),
                state TEXT NOT NULL, independent_days INTEGER NOT NULL,
                review_due TEXT)""")
            for key, name, parents, reference in points:
                db.execute("""INSERT INTO knowledge_points VALUES (?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET name=excluded.name,
                    prerequisites=excluded.prerequisites, reference=excluded.reference""",
                           (key, name, json.dumps(parents), reference))
            columns = {row[1] for row in db.execute("PRAGMA table_info(practice_attempts)")}
            if "bkt_observation" not in columns:
                db.execute("ALTER TABLE practice_attempts ADD COLUMN bkt_observation INTEGER CHECK(bkt_observation IN (0,1))")
                db.execute("UPDATE practice_attempts SET bkt_observation=1 WHERE outcome='independent_correct'")
            if "problem_id" not in columns:
                db.execute("ALTER TABLE practice_attempts ADD COLUMN problem_id TEXT")
            if "problem_role" not in columns:
                db.execute("ALTER TABLE practice_attempts ADD COLUMN problem_role TEXT NOT NULL DEFAULT 'main' CHECK(problem_role IN ('main','side_example'))")
            if "subskill" not in columns:
                db.execute("ALTER TABLE practice_attempts ADD COLUMN subskill TEXT")
            db.execute("""CREATE TABLE IF NOT EXISTS bkt_parameters (
                version TEXT PRIMARY KEY, initial REAL NOT NULL, transition REAL NOT NULL,
                guess REAL NOT NULL, slip REAL NOT NULL, calibrated INTEGER NOT NULL CHECK(calibrated IN (0,1)))""")
            db.execute("INSERT OR IGNORE INTO bkt_parameters VALUES (?,?,?,?,?,0)",
                       (MODEL_VERSION, DEFAULT.initial, DEFAULT.transition, DEFAULT.guess, DEFAULT.slip))
            db.execute("""CREATE TABLE IF NOT EXISTS bkt_mastery (
                knowledge_id TEXT NOT NULL REFERENCES knowledge_points(id),
                model_version TEXT NOT NULL REFERENCES bkt_parameters(version),
                probability REAL CHECK(probability BETWEEN 0 AND 1),
                observations INTEGER NOT NULL, PRIMARY KEY(knowledge_id, model_version))""")
            db.execute("""CREATE TABLE IF NOT EXISTS session_context (
                revision INTEGER PRIMARY KEY CHECK(revision>0), save_id TEXT NOT NULL UNIQUE,
                saved_at TEXT NOT NULL, payload TEXT NOT NULL)""")
            missing = db.execute("""SELECT id FROM knowledge_points WHERE id NOT IN
                (SELECT knowledge_id FROM bkt_mastery WHERE model_version=?)""", (MODEL_VERSION,)).fetchall()
            for (key,) in missing:
                self._update_bkt(db, key)
            initialize_schema(db)
            initialize_materials(db)

    @staticmethod
    def _update_bkt(db, key):
        values = db.execute("""SELECT initial,transition,guess,slip FROM bkt_parameters
                             WHERE version=?""", (MODEL_VERSION,)).fetchone()
        params = Parameters(*values)
        history = db.execute("""SELECT bkt_observation FROM practice_attempts
            WHERE knowledge_id=? AND problem_role!='side_example'
            ORDER BY observed_on,sequence""", (key,)).fetchall()
        state = replay((row[0] for row in history), params)
        db.execute("""INSERT INTO bkt_mastery VALUES (?,?,?,?)
            ON CONFLICT(knowledge_id,model_version) DO UPDATE SET
            probability=excluded.probability,observations=excluded.observations""",
            (key, MODEL_VERSION, state["probability"], state["observations"]))

    def record(self, attempts: list[Attempt]):
        if not 1 <= len(attempts) <= 100:
            raise ValueError("每批需要 1–100 条实际观察")
        valid_keys = {point[0] for point in self._points()}
        cleaned = []
        for attempt in attempts:
            key = _text(attempt["knowledge_id"], "知识点", 80)
            if key not in valid_keys:
                raise ValueError(f"未知知识点：{key}")
            day = date.fromisoformat(attempt["observed_on"])
            if day > today_local():
                raise ValueError("作答日期不能在未来")
            outcome = attempt["outcome"]
            if outcome not in ("explained", "incorrect", "assisted_correct", "independent_correct"):
                raise ValueError("未知作答结果")
            problem_role = attempt.get("problem_role", "main")
            if problem_role not in ("main", "side_example"):
                raise ValueError("problem_role 必须是 main 或 side_example")
            independent = attempt.get("independent")
            if independent is not None and type(independent) is not bool:
                raise ValueError("independent 必须是布尔值")
            if independent is False and outcome == "independent_correct":
                raise ValueError("独立正确与提示状态冲突")
            if independent is True and outcome in ("explained", "assisted_correct"):
                raise ValueError("讲解或提示后正确不能计入独立观察")
            # Side examples never pollute BKT or mastery state.
            if problem_role == "side_example":
                observation = None
            else:
                observation = 1 if outcome == "independent_correct" else (
                    0 if outcome == "incorrect" and independent is True else None)
            teaching_id = attempt.get("teaching_id")
            if teaching_id is not None:
                teaching_id = _text(teaching_id, "教学活动标识", 120)
            problem_id = attempt.get("problem_id")
            if problem_id is not None:
                problem_id = _text(problem_id, "题目编号", 120)
            subskill = attempt.get("subskill")
            if subskill is not None:
                subskill = _text(subskill, "细分卡点", 120)
            cleaned.append((_text(attempt["attempt_id"], "作答标识", 120), key,
                            day.isoformat(), outcome, _text(attempt["evidence"], "实际证据", 800),
                            observation, teaching_id, problem_id, problem_role, subskill))
        self.initialize()
        with closing(sqlite3.connect(self.store.database)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            inserted = 0
            changed = set()
            for row in cleaned:
                prior = db.execute(
                    """SELECT attempt_id,knowledge_id,observed_on,outcome,evidence,
                              bkt_observation,teaching_id,problem_id,problem_role,subskill
                       FROM practice_attempts WHERE attempt_id=?""",
                    (row[0],)).fetchone()
                if prior:
                    if prior != row:
                        raise ValueError(f"作答标识内容冲突：{row[0]}")
                    continue
                if row[6] is not None and not db.execute(
                    "SELECT 1 FROM teaching_sessions WHERE id=? AND ended_at IS NULL", (row[6],)
                ).fetchone():
                    raise ValueError("作答须关联尚未结束的教学活动")
                db.execute("""INSERT INTO practice_attempts
                    (attempt_id,knowledge_id,observed_on,outcome,evidence,bkt_observation,
                     teaching_id,problem_id,problem_role,subskill)
                    VALUES (?,?,?,?,?,?,?,?,?,?)""", row)
                inserted += 1
                if row[8] != "side_example":
                    changed.add(row[1])
            db.row_factory = sqlite3.Row
            for key in changed:
                history = db.execute("""SELECT observed_on,outcome FROM practice_attempts
                    WHERE knowledge_id=? AND problem_role!='side_example'
                    ORDER BY observed_on,sequence""", (key,)).fetchall()
                state = evaluate(history)
                db.execute("""INSERT INTO student_mastery VALUES (?,?,?,?)
                    ON CONFLICT(knowledge_id) DO UPDATE SET state=excluded.state,
                    independent_days=excluded.independent_days,review_due=excluded.review_due""",
                    (key, state["state"], state["independent_days"], state["review_due"]))
                self._update_bkt(db, key)
        return {"status": "saved" if inserted else "already_saved", "inserted": inserted}

    def profile(self, limit=5):
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("推荐数量须为 1–20")
        self.initialize()
        with closing(sqlite3.connect(self.store.database)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            return self._profile(db, limit)

    @staticmethod
    def _profile(db, limit):
        rows = db.execute("""SELECT k.*, m.state, m.independent_days, m.review_due,
                b.probability AS bkt_probability, b.observations AS bkt_observations,
                (SELECT count(*) FROM practice_attempts a
                 WHERE a.knowledge_id=k.id AND a.problem_role!='side_example') AS attempts
                FROM knowledge_points k LEFT JOIN student_mastery m ON k.id=m.knowledge_id
                LEFT JOIN bkt_mastery b ON k.id=b.knowledge_id AND b.model_version=?
                ORDER BY k.rowid""", (MODEL_VERSION,)).fetchall()
        points = []
        for row in rows:
            point = dict(row)
            point["prerequisites"] = json.loads(point["prerequisites"])
            point["state"] = point["state"] or "unassessed"
            point["independent_days"] = point["independent_days"] or 0
            points.append(point)
        day = today_local().isoformat()
        parameters = dict(db.execute("SELECT * FROM bkt_parameters WHERE version=?",
                                     (MODEL_VERSION,)).fetchone())
        return {"as_of": day, "knowledge": points, "bkt_parameters": parameters,
                "recommendations": recommend(points, day, limit)}

    def recovery(self, limit=5, *, read_only=False):
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("推荐数量须为 1–20")
        if not read_only:
            self.initialize()
        cfg = load_course_config(self.store.project_root)
        database = self.store.database.as_uri() + "?mode=ro" if read_only else self.store.database
        with closing(sqlite3.connect(database, uri=read_only)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            checkpoint = db.execute("""SELECT revision,saved_at,payload FROM checkpoints
                                       ORDER BY revision DESC LIMIT 1""").fetchone()
            progress = {"status": "empty", "revision": 0, "saved_at": None, "progress": None}
            if checkpoint:
                progress = {"status": "loaded", "revision": checkpoint[0],
                            "saved_at": checkpoint[1], "progress": json.loads(checkpoint[2])}
            session = latest(db)
            directive = build_resume_directive(session, progress, cfg.default_presentation_prefs)
            return {
                "resume_directive": directive,
                "progress": progress,
                "session": session,
                "profile": self._profile(db, limit),
            }

    def history(self, knowledge_id: str):
        self.initialize()
        with closing(sqlite3.connect(self.store.database)) as db:
            db.row_factory = sqlite3.Row
            if not db.execute("SELECT 1 FROM knowledge_points WHERE id=?", (knowledge_id,)).fetchone():
                raise ValueError("未知知识点")
            return [dict(row) for row in db.execute("""SELECT attempt_id,observed_on,outcome,evidence,
                bkt_observation,teaching_id,problem_id,problem_role,subskill
                FROM practice_attempts WHERE knowledge_id=?
                ORDER BY observed_on DESC,sequence DESC LIMIT 30""",
                (knowledge_id,))]
