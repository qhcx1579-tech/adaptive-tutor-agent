"""Register the module in its enclosing project's Codex configuration."""

import site
import os
import sys
from collections.abc import MutableMapping
from importlib import import_module
from pathlib import Path
from tempfile import NamedTemporaryFile


SERVER_NAME = "project_memory"
SERVER_MODULE = "project_memory.mcp_server"


def _ordinary_path(path: Path) -> None:
    if path.is_symlink() or path.is_junction():
        raise ValueError(f"配置和临时目录必须位于项目内的普通路径：{path}")


def configure(project_root: Path, python: Path) -> tuple[Path, bool]:
    import tomlkit

    def get_table(parent, key):
        if key not in parent:
            parent[key] = tomlkit.table()
        table = parent[key]
        if not isinstance(table, MutableMapping):
            raise ValueError(f"{key} 必须是 TOML 表")
        return table

    project_root = project_root.resolve(strict=True)
    python = python.resolve(strict=True)
    config = project_root / ".codex" / "config.toml"
    temp = project_root / SERVER_NAME / ".tmp"
    for path in (config.parent, config, temp.parent, temp):
        _ordinary_path(path)

    original = config.read_bytes() if config.exists() else b""
    document = tomlkit.parse(original.decode("utf-8-sig"))
    servers = get_table(document, "mcp_servers")
    server = get_table(servers, SERVER_NAME)
    if "url" in server or ("command" in server and SERVER_MODULE not in (server.get("args") or [])):
        raise ValueError("已存在其他同名 MCP 服务，请保留原配置并改用其他名称")

    values = {
        "command": str(python),
        "args": ["-S", "-B", "-X", "utf8", "-m", SERVER_MODULE],
        "cwd": str(project_root),
    }
    if server.get("enabled") is False:
        values["enabled"] = True
    for key, value in values.items():
        if server.get(key) != value:
            server[key] = value
    env = get_table(server, "env")
    for key in ("TEMP", "TMP"):
        if env.get(key) != str(temp):
            env[key] = str(temp)
    dependencies = os.environ.get("PROJECT_MEMORY_DEPS")
    if dependencies:
        if env.get("PROJECT_MEMORY_DEPS") != dependencies:
            env["PROJECT_MEMORY_DEPS"] = dependencies
    elif "PROJECT_MEMORY_DEPS" in env:
        del env["PROJECT_MEMORY_DEPS"]

    rendered = tomlkit.dumps(document).encode("utf-8")
    temp.mkdir(exist_ok=True)
    if rendered == original:
        return config, False

    config.parent.mkdir(exist_ok=True)
    staging_path = None
    try:
        with NamedTemporaryFile(dir=config.parent, prefix=".project-memory-", delete=False) as staging:
            staging_path = Path(staging.name)
            staging.write(rendered)
        _ordinary_path(config)
        current = config.read_bytes() if config.exists() else b""
        if current != original:
            raise RuntimeError("配置刚被其他进程修改，请重新执行启用脚本")
        staging_path.replace(config)
    finally:
        if staging_path is not None:
            staging_path.unlink(missing_ok=True)
    return config, True


if __name__ == "__main__":
    module_dir = Path(__file__).resolve().parent
    site.addsitedir(os.environ.get("PROJECT_MEMORY_DEPS", str(module_dir / ".deps")))
    try:
        import_module("mcp.server")
        path, changed = configure(module_dir.parent, Path(sys.executable))
    except ImportError as error:
        raise SystemExit(
            "本项目的 Python 依赖不可用。请连同 .deps 一起复制，或先安装 requirements.txt。"
        ) from error
    except (OSError, ValueError, RuntimeError) as error:
        raise SystemExit(f"项目记忆配置失败：{error}") from error
    print(f"{'已写入' if changed else '已就绪'}项目级配置：{path}")
