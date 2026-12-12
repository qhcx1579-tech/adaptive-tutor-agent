"""End-to-end regression tests for recovery, evidence and source attribution."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from project_memory.context import ContextStore
from project_memory.learning import LearningStore, today_local
from project_memory.materials import MaterialsStore
from project_memory.store import ProgressStore


class TutoringRegressionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        (self.root / "course.json").write_text(json.dumps({"knowledge_file": "knowledge.json"}), encoding="utf-8")
        points = [
            {"id": "topic_basics", "name": "基础概念", "reference": "01、02、03、04、05、06、07、08、09、10、11、12"},
            {"id": "topic_core", "name": "核心方法", "reference": "23、24"},
        ]
        (self.root / "knowledge.json").write_text(json.dumps(points), encoding="utf-8")
        self.store = ProgressStore(self.root)
        self.learning = LearningStore(self.store)
        self.context = ContextStore(self.learning)
        self.materials = MaterialsStore(self.store)
        self.learning.initialize()

    def test_original_problem_survives_side_example_and_new_chat_recovery(self):
        """原题 -> 插入对照题 -> 回原题 -> 新聊天继续（旧 checkpoints.next_topic 冲突）."""
        # Stale checkpoint pointing to a different action ("跳到另一种题型")
        self.store.save(
            save_id="old-close",
            expected_revision=0,
            topics=[{"name": "基础概念", "status": "covered"}],
            mistakes=[],
            next_topic="跳到另一种题型。",
        )

        original = {
            "problem_id": "custom:classification",
            "canonical_statement": "根据段落判断叙述视角，并说明理由。",
            "source_type": "screenshot",
            "source_ref": "用户截图确认的原题",
            "knowledge_id": "topic_core",
            "step_checkpoints": [
                {"step": "找出人称标记", "status": "independent_correct"},
                {
                    "step": "区分叙述者与人物",
                    "status": "blocked",
                    "missing_links": [
                        "哪一句属于人物对白",
                        "人称标记指向谁",
                        "怎样判定叙述视角",
                    ],
                },
            ],
        }

        # Step 1: Lock original problem
        r1 = self.context.save(
            "turn-1-original",
            0,
            {
                "status": "active",
                "goal": "用初等找出人称标记并判断解的情况",
                "source": "用户截图确认的原题",
                "current_step": "已识别人称标记，待判断视角",
                "confirmed": "独立识别人称标记",
                "unresolved": "区分叙述者与人物",
                "next_action": "解释人物对白如何影响判断",
                "active_problem": original,
                "side_example": None,
                "presentation_prefs": {
                    "no_tables": True,
                    "keep_original_math_notation": True,
                    "line_by_line": True,
                },
            },
        )
        self.assertEqual(r1["status"], "saved")

        # Step 2: Insert a contrast example WITHOUT overwriting active_problem
        r2 = self.context.save(
            "turn-2-side-example",
            r1["revision"],
            {
                "status": "active",
                "goal": "用初等找出人称标记并判断解的情况",
                "source": "用户截图确认的原题",
                "current_step": "插入对照小例子讲解人物对白",
                "confirmed": "独立识别人称标记",
                "unresolved": "人物对白如何标记",
                "next_action": "辨认对白后回到原题",
                "active_problem": original,
                "side_example": {
                    "example_id": "side:dialogue",
                    "statement": "她说：我到了。",
                    "purpose": "区分叙述者的人称与对白中的人称",
                },
                "presentation_prefs": {
                    "no_tables": True,
                    "keep_original_math_notation": True,
                    "line_by_line": True,
                },
            },
        )
        self.assertEqual(r2["status"], "saved")

        # Step 3: User asks to return to original problem -> clear side_example
        r3 = self.context.save(
            "turn-3-return-original",
            r2["revision"],
            {
                "status": "active",
                "goal": "用初等找出人称标记并判断解的情况",
                "source": "用户截图确认的原题",
                "current_step": "回到原题，按段落定位证据",
                "confirmed": "独立识别人称标记",
                "unresolved": "区分叙述者与人物",
                "next_action": "从原题继续逐行说明",
                "active_problem": original,
                "side_example": None,
                "presentation_prefs": {
                    "no_tables": True,
                    "keep_original_math_notation": True,
                    "line_by_line": True,
                },
            },
        )
        self.assertEqual(r3["status"], "saved")

        # Step 4: Simulate brand new chat recovery
        recovered = LearningStore(ProgressStore(self.root)).recovery()
        directive = recovered["resume_directive"]
        self.assertEqual(directive["authority"], "session_context")
        self.assertEqual(directive["mode"], "resume_active_problem")
        self.assertTrue(directive["superseded_progress_next_topic"])
        self.assertEqual(directive["active_problem"]["problem_id"], "custom:classification")
        self.assertEqual(directive["active_problem"]["canonical_statement"], "根据段落判断叙述视角，并说明理由。")
        self.assertIsNone(directive["side_example"])
        self.assertEqual(len(directive["blocked_steps"]), 1)
        self.assertEqual(directive["blocked_steps"][0]["step"], "区分叙述者与人物")
        self.assertTrue(directive["presentation_prefs"]["no_tables"])
        self.assertTrue(directive["presentation_prefs"]["keep_original_math_notation"])

    def test_side_example_mistake_does_not_pollute_mastery_or_bkt(self):
        """对照题或接错题的错误不污染主知识点掌握度与 BKT."""
        day = today_local().isoformat()
        self.learning.record([
            {
                "attempt_id": "main-markers-ok",
                "knowledge_id": "topic_basics",
                "observed_on": day,
                "outcome": "independent_correct",
                "evidence": "独立识别两处人称标记",
                "problem_id": "custom:classification",
                "problem_role": "main",
                "subskill": "identify_markers",
            },
            {
                "attempt_id": "side-read-mistake",
                "knowledge_id": "topic_core",
                "observed_on": day,
                "outcome": "incorrect",
                "independent": True,
                "evidence": "把人物对白误判为叙述者的文字",
                "problem_id": "side:dialogue",
                "problem_role": "side_example",
                "subskill": "distinguish_dialogue",
            },
        ])
        profile = {p["id"]: p for p in self.learning.profile()["knowledge"]}
        self.assertEqual(profile["topic_basics"]["state"], "independent")
        self.assertEqual(profile["topic_basics"]["bkt_observations"], 1)
        # topic_core must remain unassessed (NOT downgraded to needs_review) and have 0 BKT observations
        self.assertEqual(profile["topic_core"]["state"], "unassessed")
        self.assertEqual(profile["topic_core"]["bkt_observations"], 0)
        # Still auditable in learning_history
        history = self.learning.history("topic_core")
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["problem_role"], "side_example")

    def test_material_traceability_prepared_vs_taught_vs_independent(self):
        """入库资料 Ready 后能追溯已备课、已讲过、已独立练过，并在恢复摘要推送未讲课堂题."""
        base = self.root / "学习资料"
        img23 = base / "题目" / "分类练习" / "23-分类练习.jpg"
        img23.parent.mkdir(parents=True)
        img23.write_bytes(b"q23-image")
        note = base / "课堂笔记" / "课堂示例索引.md"
        note.parent.mkdir(parents=True)
        note.write_text("# 课堂记录\n关联 [题23](../题册.md#23)\n", encoding="utf-8")
        (base / "题册.md").write_text(
            "### 23　识别叙述视角\n[原图](题目/分类练习/23-分类练习.jpg)\n",
            encoding="utf-8",
        )
        (base / "复习计划.md").write_text(
            "重点复习 23，[课堂笔记](课堂笔记/课堂示例索引.md)\n",
            encoding="utf-8",
        )

        # Mark both ingested files Ready
        for path in (img23, note):
            rel = self.materials.relative(path)
            row = next(r for r in self.materials.inspect()["files"] if r["path"] == rel)
            res = self.materials.record(rel, row["sha256"], "Ready", "已核对题面与笔记")
            self.assertEqual(res["status"], "saved")

        # Before teaching: q23 is prepared & appears in untaught_classroom_questions
        summary = self.materials.recovery_summary()
        self.assertEqual(summary["coverage_counts"], {"prepared": 1, "taught": 0, "independent_practiced": 0})
        self.assertEqual(len(summary["untaught_classroom_questions"]), 1)
        self.assertEqual(summary["untaught_classroom_questions"][0]["question_id"], "23")
        self.assertIn("学习资料/题目/分类练习/23-分类练习.jpg",
                      summary["untaught_classroom_questions"][0]["images"])

        # During lesson: cite q23 image and mark taught
        u1 = self.materials.record_usage(
            usage_id="use-23-img",
            material_path="学习资料/题目/分类练习/23-分类练习.jpg",
            stage="taught",
            evidence="按老师课堂讲法讲解题23原图",
            question_id="23",
        )
        self.assertEqual(u1["status"], "saved")
        # Idempotent retry
        u1_retry = self.materials.record_usage(
            usage_id="use-23-img",
            material_path="学习资料/题目/分类练习/23-分类练习.jpg",
            stage="taught",
            evidence="按老师课堂讲法讲解题23原图",
            question_id="23",
        )
        self.assertEqual(u1_retry["status"], "already_saved")

        after_taught = self.materials.recovery_summary()
        self.assertEqual(after_taught["coverage_counts"], {"prepared": 0, "taught": 1, "independent_practiced": 0})
        self.assertEqual(after_taught["untaught_classroom_questions"], [])
        self.assertEqual(len(self.materials.usage_history(question_id="23")), 1)

        # After independent practice
        self.materials.record_usage(
            usage_id="use-23-indep",
            material_path="学习资料/题目/分类练习/23-分类练习.jpg",
            stage="independent_practiced",
            evidence="学生独立完成题23判定",
            question_id="23",
        )
        after_indep = self.materials.recovery_summary()
        self.assertEqual(after_indep["coverage_counts"], {"prepared": 0, "taught": 0, "independent_practiced": 1})

    def test_course_json_supports_course_without_book(self):
        """多课程复用：无题册的讲义/笔记型课程通过 course.json 正常运行."""
        other_root = Path(self.enterContext(TemporaryDirectory()))
        (other_root / "course.json").write_text(
            json.dumps({
                "course_id": "language-course",
                "course_name": "语言入门",
                "materials_dir": "学习资料",
                "book_file": None,
                "plan_file": None,
                "knowledge_file": "course_knowledge.json",
                "default_presentation_prefs": {"no_tables": True, "line_by_line": True},
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        (other_root / "course_knowledge.json").write_text(
            json.dumps([{"id": "word_order", "name": "基本语序", "prerequisites": [], "reference": "Ch3"}], ensure_ascii=False),
            encoding="utf-8",
        )
        note = other_root / "学习资料" / "课堂笔记" / "第3课-语序.md"
        note.parent.mkdir(parents=True)
        note.write_text("# 基本语序\n陈述句示例", encoding="utf-8")

        store = ProgressStore(other_root)
        learning = LearningStore(store)
        materials = MaterialsStore(store)
        learning.initialize()

        audit = materials.inspect()
        self.assertEqual(audit["counts"]["Pending"], 1)
        row = audit["files"][0]
        self.assertEqual(materials.record(row["path"], row["sha256"], "Ready", "已核对讲义")["status"], "saved")
        self.assertEqual(materials.inspect()["status"], "ready")
        rec = learning.recovery()
        self.assertTrue(rec["resume_directive"]["presentation_prefs"]["no_tables"])
        self.assertEqual(rec["profile"]["knowledge"][0]["id"], "word_order")

    def test_shared_note_attribution_does_not_leak_to_other_questions(self):
        """同一份课堂笔记关联多道题时，只登记其中一道题不扩散到其他题."""
        base = self.root / "学习资料"
        img23 = base / "题目" / "分类练习" / "23-分类练习.jpg"
        img24 = base / "题目" / "分类练习" / "24-改写练习.jpg"
        img23.parent.mkdir(parents=True)
        img23.write_bytes(b"q23-image")
        img24.write_bytes(b"q24-image")
        note = base / "课堂笔记" / "课堂示例索引.md"
        note.parent.mkdir(parents=True)
        note.write_text("# 课堂记录\n[题23](../题册.md#23)\n[题24](../题册.md#24)\n", encoding="utf-8")
        (base / "题册.md").write_text(
            "### 23　识别叙述视角\n[原图](题目/分类练习/23-分类练习.jpg)\n"
            "### 24　列组合\n[原图](题目/分类练习/24-改写练习.jpg)\n",
            encoding="utf-8",
        )
        (base / "复习计划.md").write_text(
            "复习 23、24，[笔记](课堂笔记/课堂示例索引.md)\n",
            encoding="utf-8",
        )
        for p in (img23, img24, note):
            rel = self.materials.relative(p)
            row = next(r for r in self.materials.inspect()["files"] if r["path"] == rel)
            self.assertEqual(self.materials.record(rel, row["sha256"], "Ready", "已核对")["status"], "saved")

        # Cite the shared note explicitly for Q23 only
        self.materials.record_usage(
            usage_id="use-shared-note-q23",
            material_path="学习资料/课堂笔记/课堂示例索引.md",
            stage="taught",
            evidence="引用示例课堂笔记讲第23题",
            question_id="23",
        )
        summary = self.materials.recovery_summary()
        self.assertEqual(summary["coverage_counts"], {"prepared": 1, "taught": 1, "independent_practiced": 0})
        untaught_ids = [item["question_id"] for item in summary["untaught_classroom_questions"]]
        self.assertEqual(untaught_ids, ["24"])

    def test_recovery_summary_prioritizes_focus_knowledge_and_classroom_notes(self):
        """恢复摘要按当前关注知识点与近期课堂笔记优先返回待讲题，不被前10道旧题挤出."""
        base = self.root / "学习资料"
        book_lines = []
        plan_qids = []
        for idx in range(1, 13):
            qid = f"{idx:02d}"
            img = base / "题目" / "基础" / f"{qid}.jpg"
            img.parent.mkdir(parents=True, exist_ok=True)
            img.write_bytes(f"img-{qid}".encode())
            book_lines.append(f"### {qid}　旧题{qid}\n[原图](题目/基础/{qid}.jpg)\n")
            plan_qids.append(qid)
        img23 = base / "题目" / "分类练习" / "23.jpg"
        img23.parent.mkdir(parents=True, exist_ok=True)
        img23.write_bytes(b"img-23")
        note = base / "课堂笔记" / "近期课堂.md"
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text("[题23](../题册.md#23)\n", encoding="utf-8")
        book_lines.append("### 23　课堂新题\n[原图](题目/分类练习/23.jpg)\n")
        plan_qids.append("23")
        (base / "题册.md").write_text("".join(book_lines), encoding="utf-8")
        (base / "复习计划.md").write_text(
            "复习 " + "、".join(plan_qids) + "\n[笔记](课堂笔记/近期课堂.md)\n",
            encoding="utf-8",
        )
        for row in self.materials.inspect()["files"]:
            self.materials.record(row["path"], row["sha256"], "Ready", "已核对")

        summary = self.materials.recovery_summary(
            max_untaught=5,
            focus_knowledge_ids=["topic_core"],
        )
        self.assertEqual(summary["untaught_total"], 13)
        self.assertEqual(summary["untaught_classroom_questions"][0]["question_id"], "23")
