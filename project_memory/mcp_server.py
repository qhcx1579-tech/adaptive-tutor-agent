"""Expose learning progress, knowledge tracking and session recovery."""

import os
import site
from pathlib import Path

from .context import ContextStore, SessionContext
from .learning import Attempt, LearningStore
from .materials import MaterialsStore
from .skill_evolution.evolution import Evolution
from .store import Mistake, ProgressStore, Topic


INSTRUCTIONS = (
    "这是当前项目的进度库。每次恢复学习（包括新聊天或上下文压缩后）先调用 recover_learning_context，"
    "严格按返回的 resume_directive 裁决执行：当 authority=session_context 时，以 active_problem 和 blocked_steps 为唯一权威，"
    "忽略已过期的 progress.next_topic。插入对照小例子时只写 side_example，严禁覆盖 active_problem；"
    "用户要求回原题时清空 side_example 并原样恢复 active_problem.canonical_statement。"
    "始终遵守 resume_directive.presentation_prefs，保留原资料中的术语与符号。"
    "需要选新题或衔接课堂资料时，优先查看 materials.untaught_classroom_questions 并引用对应原图与课堂笔记，"
    "授课引用后通过 record_material_usage 或 save_session_context.used_materials 登记 cited_in_lesson / taught / independent_practiced，"
    "让“已备课、已讲过、已独立练过”可追溯。"
    "实际作答后调用 record_attempts，对照练习务必标 problem_role='side_example'（不污染掌握度与 BKT），"
    "主问题作答附 problem_id 与细分 subskill；独立答错须明确 independent=true 才计入 BKT。"
    "开始新题、插入或退出对照题、解决卡点或停课时调用 save_session_context，使用读到的 revision 与稳定 save_id。"
    "收课同时保存 save_progress 并 finish_teaching 后调用 evaluate_teaching；"
    "只有用户明确确认后才调用 activate_skill_version。"
)


def create_server(store: ProgressStore):
    from mcp.server import MCPServer
    from mcp.types import ToolAnnotations

    server = MCPServer("project_memory", instructions=INSTRUCTIONS)
    learning = LearningStore(store)
    contexts = ContextStore(learning)
    evolution = Evolution(learning)
    materials = MaterialsStore(store)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def load_progress() -> dict:
        """新聊天恢复学习前，读取当前项目的最新进度。"""
        return store.load()

    @server.tool(annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False
    ))
    def save_progress(
        save_id: str,
        expected_revision: int,
        topics: list[Topic],
        mistakes: list[Mistake],
        next_topic: str,
    ) -> dict:
        """收课或用户要求保存时提交完整进度。同一次重试沿用保存标识。"""
        return store.save(
            save_id=save_id,
            expected_revision=expected_revision,
            topics=topics,
            mistakes=mistakes,
            next_topic=next_topic,
        )

    @server.tool()
    def load_learning_profile(limit: int = 5) -> dict:
        """读取知识点掌握状态、前置依赖和到期复习推荐。"""
        return learning.profile(limit)

    @server.tool(annotations=ToolAnnotations(destructiveHint=False, idempotentHint=True, openWorldHint=False))
    def record_attempts(attempts: list[Attempt]) -> dict:
        """记录实际教学观察和作答证据，自动更新掌握状态（side_example 不污染掌握度）。"""
        return learning.record(attempts)

    @server.tool()
    def learning_history(knowledge_id: str) -> list[dict]:
        """查询一个知识点最近30条实际学习证据。"""
        return learning.history(knowledge_id)

    @server.tool()
    def recover_learning_context(limit: int = 5, read_only: bool = False) -> dict:
        """恢复学习断点与资料摘要。read_only=True 时仅读取已初始化的数据库。"""
        rec = learning.recovery(limit, read_only=read_only)
        focus_ids = [r["id"] for r in rec["profile"].get("recommendations", ())]
        active_prob = rec["resume_directive"].get("active_problem")
        if isinstance(active_prob, dict) and active_prob.get("knowledge_id"):
            focus_ids.insert(0, active_prob["knowledge_id"])
        return {**rec, "materials": materials.recovery_summary(focus_knowledge_ids=focus_ids)}

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def audit_materials() -> dict:
        """检查课堂资料的版本、阅读回执、题册关联及已备课/已讲过/已独立练过覆盖率。"""
        learning.initialize()
        return materials.inspect()

    @server.tool(annotations=ToolAnnotations(destructiveHint=False, idempotentHint=True, openWorldHint=False))
    def record_material_review(path: str, sha256: str, status: str, evidence: str) -> dict:
        """在实际阅读核对后登记相对路径、当前哈希、Reviewed/NeedsReview/Ready 和具体证据。"""
        learning.initialize()
        return materials.record(path, sha256, status, evidence)

    @server.tool(annotations=ToolAnnotations(destructiveHint=False, idempotentHint=True, openWorldHint=False))
    def record_material_usage(
        usage_id: str,
        material_path: str,
        stage: str,
        evidence: str,
        session_id: str | None = None,
        question_id: str | None = None,
    ) -> dict:
        """登记入库资料在实际授课中的使用记录（cited_in_lesson / taught / independent_practiced）。"""
        learning.initialize()
        return materials.record_usage(
            usage_id=usage_id,
            material_path=material_path,
            stage=stage,
            evidence=evidence,
            session_id=session_id,
            question_id=question_id,
        )

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def material_usage_history(
        question_id: str | None = None,
        material_path: str | None = None,
        limit: int = 30,
    ) -> list[dict]:
        """查询某题号或某资料在授课中的实际引用记录。"""
        learning.initialize()
        return materials.usage_history(question_id=question_id, material_path=material_path, limit=limit)

    @server.tool(annotations=ToolAnnotations(destructiveHint=False, idempotentHint=True, openWorldHint=False))
    def save_session_context(save_id: str, expected_revision: int, context: SessionContext) -> dict:
        """保存结构化原题锚点、对照题、卡点与排版偏好；支持附带 used_materials 同步记录资料使用。"""
        used_materials = context.get("used_materials")
        result = contexts.save(save_id, expected_revision, context)
        if result.get("status") in ("saved", "already_saved") and used_materials:
            recorded = []
            for item in used_materials:
                recorded.append(materials.record_usage(
                    usage_id=item["usage_id"],
                    material_path=item["material_path"],
                    stage=item["stage"],
                    evidence=item["evidence"],
                    session_id=item.get("session_id"),
                    question_id=item.get("question_id"),
                ))
            result = {**result, "recorded_materials": recorded}
        return result

    @server.tool()
    def skill_status() -> dict:
        """查询项目正式技能路径、未结束教学活动、候选和历史版本。"""
        return evolution.status()

    @server.tool()
    def start_teaching(session_id: str, knowledge_id: str, method: str) -> dict:
        """固定当前教学活动的正式技能版本，并记录实际讲法。"""
        result = evolution.start(session_id, knowledge_id, method)
        audit = materials.recovery_summary()
        return {**result, "material_check": audit}

    @server.tool()
    def record_teaching_feedback(feedback_id: str, session_id: str, category: str, kind: str, evidence: str) -> dict:
        """记录真实反馈原话。分类 continuity/density/symbol_source/transfer/visual_alignment，kind 为 issue 或 positive。"""
        return evolution.feedback(feedback_id, session_id, category, kind, evidence)

    @server.tool()
    def finish_teaching(session_id: str) -> dict:
        """结束教学活动，记录相关作答及 BKT 前后观察情况。"""
        return evolution.finish(session_id)

    @server.tool()
    def evaluate_teaching() -> dict:
        """收课后依据实际反馈构建候选、运行验证，保留正式版本。"""
        return evolution.evaluate()

    @server.tool()
    def activate_skill_version(version: str, expected_active: str, decision: str) -> dict:
        """仅用户明确确认后发布候选或回滚历史版本，decision 保存用户确认原话。"""
        return evolution.activate(version, expected_active, decision)

    return server


if __name__ == "__main__":
    # Include the project dependencies and their Windows wheel path files.
    site.addsitedir(os.environ.get("PROJECT_MEMORY_DEPS", str(Path(__file__).with_name(".deps"))))
    create_server(ProgressStore(Path.cwd())).run(transport="stdio")
