---
name: example-tutor
description: 根据已核对的教材、学习进度和独立作答证据开展跨学科带练、批改与复习。
---

# 示例教学技能

## 续课与选题

读取 `recover_learning_context`。当 `resume_directive.authority=session_context` 时，沿用原题和卡点。先核对资料的 `readable` 来源与课程范围。存在固定闭卷题池时从题池选题，其次选已核对的待讲题。

## 带练与复测

新综合题先让学生说出题型、识别信号和第一步。根据教材逐步讲清步骤与依据，末尾留一道能动手的单步任务。提示后的答案记为 `assisted_correct`。闭卷独立补测卡点成功后再推进，局部证据只归给实际完成的步骤。

将对照题放入 `side_example`，作答标为 `problem_role="side_example"`。恢复原题时清空对照题，继续使用完整原题。独立答错时明确登记 `independent=true`。

## 证据与收课

每次使用原题或讲义后登记 `record_material_usage`，按实际行为选择阶段。保存当前会话与学习进度，再结束教学活动。当前活动始终沿用已锁定的技能版本。候选规则通过校验后，只有得到用户明确同意才可以发布或回滚。
