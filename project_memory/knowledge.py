"""Default curriculum. Each row contains an ID, label, prerequisites and source reference."""

POINTS = (
    ("topic_basics", "基础概念", (), ""),
    ("topic_core", "核心方法", ("topic_basics",), ""),
    ("topic_applied", "综合应用", ("topic_core",), ""),
)
