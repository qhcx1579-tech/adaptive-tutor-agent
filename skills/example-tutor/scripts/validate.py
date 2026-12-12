"""Validate core framework contracts before activating the example skill."""

import re
from pathlib import Path


def main():
    skill = Path(__file__).resolve().parents[1]
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    frontmatter = re.match(r"\A---\n(.*?)\n---\n", text, re.DOTALL)
    if not frontmatter:
        raise SystemExit("SKILL.md 缺少 frontmatter")

    metadata = frontmatter.group(1)
    name = re.search(r"^name: ([a-z0-9]+(?:-[a-z0-9]+)*)$", metadata, re.MULTILINE)
    if not name or name.group(1) != skill.name or len(skill.name) > 64:
        raise SystemExit("技能名称必须符合命名规则并与目录一致")
    if not re.search(r"^description: \S[^\n]*$", metadata, re.MULTILINE):
        raise SystemExit("SKILL.md 缺少非空 description")

    body = text[frontmatter.end():]
    required = ("resume_directive", "side_example", "assisted_correct", "record_material_usage", "闭卷")
    missing = [item for item in required if item not in body]
    if missing:
        raise SystemExit("缺少教学约束：" + "、".join(missing))
    print("示例教学技能验证通过")


if __name__ == "__main__":
    main()
