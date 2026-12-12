"""Initialize the project and verify a genuine stdio MCP connection."""

import argparse
import asyncio
import json
import os
import site
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from .learning import LearningStore
from .store import ProgressStore
from .skill_evolution.evolution import Evolution
from .portable import export_project


async def verify(root, dependencies):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = {**os.environ, "PROJECT_MEMORY_DEPS": str(dependencies),
           "TEMP": str(root / "project_memory" / ".tmp"), "TMP": str(root / "project_memory" / ".tmp")}
    params = StdioServerParameters(command=sys.executable,
        args=["-S", "-B", "-X", "utf8", "-m", "project_memory.mcp_server"], cwd=str(root), env=env)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = {tool.name for tool in (await session.list_tools()).tools}
            for name in ("recover_learning_context", "skill_status", "audit_materials", "record_material_review"):
                if name not in tools:
                    raise RuntimeError(f"缺少 MCP 工具 {name}")
                if name == "record_material_review":
                    continue
                result = await session.call_tool(name)
                if result.is_error:
                    raise RuntimeError(f"MCP 调用失败：{name}")
            return sorted(tools)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--export-to", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    dependencies = Path(os.environ.get("PROJECT_MEMORY_DEPS", str(root / "project_memory" / ".deps")))
    site.addsitedir(str(dependencies))
    store = ProgressStore(root)
    learning = LearningStore(store)
    skill = Evolution(learning).bootstrap()
    recovered = learning.recovery()
    with closing(sqlite3.connect(store.database)) as db:
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",) or db.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("数据库完整性检查失败")
    tools = asyncio.run(verify(root, dependencies))
    print(json.dumps({"status": "ready", "tools": len(tools), "tool_names": tools, "skill": skill,
        "progress_revision": recovered["progress"]["revision"],
        "session_revision": recovered["session"]["revision"]}, ensure_ascii=False))
    if args.export_to:
        print(export_project(store, args.export_to))


if __name__ == "__main__":
    main()
