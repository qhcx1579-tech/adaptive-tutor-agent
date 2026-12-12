# 自适应教学 Agent

一个可在 Windows 的 Codex 项目中使用的跨学科教学模板。课程的材料、知识点、教学技能和进度分别配置，适用于 C 语言、英语、物理等课程。

- **MCP stdio** 把续课、作答、资料核对和技能管理工具提供给 Codex。
- **SQLite 状态机** 保存原题、卡点、下一步及学习记录。会话 revision 和稳定记录 ID 处理并发与重复提交。
- **BKT** 根据合格的独立作答更新知识点掌握度，辅助复习排序。提示后作答和对照题不进入主课 BKT。
- **资料溯源** 用 SHA-256 和阅读回执确认资料版本，用使用记录区分引用、讲解与独立练习。
- **受控 Skill 迭代** 将已结束活动中的问题反馈转成候选规则。候选经校验后由用户明确批准发布或回滚。

## 四步开始

1. **下载或克隆。** Windows x64 绿色包完整解压后即可离线初始化，依赖预装在 `runtime/python/Lib/site-packages/`。GitHub 源码版需要 Windows Python 3.12+ 和可用的 `python -m pip`，首次安装需要联网。
2. **放入自己的资料。** 在根目录新建 `学习资料/`。可将题目照片、录音整理稿、课件和讲义分别放到 `题目/`、`课堂笔记/`、`课件/`、`讲义/` 子目录。资料也可先放在资料目录根部，再让 Codex 按冷启动提示词整理。
3. **初始化。** 在项目根目录运行 `.\setup.ps1`。若命令行有多个 Python，用 `.\setup.ps1 -PythonPath (Get-Command python.exe).Source` 或传入已安装解释器的实际路径。成功时会输出 `status: ready`、MCP 工具名称、技能版本和进度 revision。未建个人课程时，初始化使用示例配置与三个空白知识点。
4. **重启 Codex 并打开项目。** 若客户端询问，信任这个从已核实来源下载的项目。发送下方冷启动提示词。课程文件生成后，Codex 会重新运行初始化并核对审计状态。MCP 工具出现在列表后发送「开始学习」，或用「继续上次学习」恢复保存的题和卡点。

## 新用户冷启动提示词

> 请读取本项目 `学习资料/` 里的课件、题目照片和录音整理稿，按实际资料为我建立一门本地课程。保留原件，整理可读稿并链接来源，把无法核实的内容标为待确认。生成根目录的 `course.json`、`学习资料/知识点.json`、`学习资料/教学技能/<skill-name>/SKILL.md` 及其 `scripts/validate.py`、`学习资料/复习计划.md`。有题目时生成 `学习资料/题册.md`，按教材方法填写完整题干和原件链接，为每道题分配稳定编号并建立知识点、计划与资料的关联。根据资料生成无环的先修依赖和闭卷复测安排，缺少日期时用按周计划。以 `course.example.json` 和 `skills/example-tutor/` 为范本，使用学科专属技能名及独立的 `学习数据/<course-id>/进度.sqlite3`，保留已有学习记录。运行 `.\setup.ps1` 校验初始化和正式技能。用 MCP 审计资料，对实际核验的版本登记回执。仅按真实作答记录掌握度。列出已准备的内容、待确认之处和第一道可独立完成的练习。

## 课程配置与可移植性

- `knowledge_file` 对应一个 JSON 数组，每项包含 `id`、`name`、`prerequisites` 和 `reference`。例如 `{"id":"topic_core","name":"核心方法","prerequisites":["topic_basics"],"reference":"02"}`。`null` 使用内置示例。题册用 `### 02 题目标题`。知识点 `reference`、复习计划与素材链接使用相同题号，题号至少两位。无题册的课程可将 `book_file` 设为 `null`。
- 技能从 `学习资料/教学技能/<skill-name>/` 或 `skills/<skill-name>/` 初始化。已有技能压缩包时可通过项目相对路径配置 `base_skill_archive`。自定义技能应从示例继承续课、证据和复测规则，修改技能名及校验器以匹配课程。初始技能和后续候选均以哈希快照保存。
- 默认优先使用内置 Python。若无法加载 MCP 或 tomlkit，初始化会停止。请重新完整解压绿色包，检查 `runtime/python/python312._pth` 中的 `..\..` 和 `Lib\site-packages`，或用 `-PythonPath` 明确指定外部 Python。
- 无内置运行时的源码版按 `project_memory/requirements.txt` 将依赖安装到 `project_memory/.deps-<解释器及架构>/`。`runtime/` 和本机依赖均由 `.gitignore` 排除。发布时仅打包干净源码、同架构的嵌入式运行时、预装依赖和相应授权文件。
- `.\setup.ps1 -ExportTo <尚不存在的目录>` 用于个人跨机迁移，会复制当前课程资料、数据库及技能版本。迁移包包含个人数据，请私下保管。公开模板的源码可从干净副本提交。
- 运行单元测试：`python -B -X utf8 -m unittest discover -s project_memory/tests`。绿色包环境可把命令开头的 `python` 替换为 `.\runtime\python\python.exe`。
