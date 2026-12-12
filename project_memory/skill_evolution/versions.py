"""Immutable project-local tutor skill archives and validated snapshots."""

import hashlib
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath


RULES = {
    "continuity": "讲解发生断点时，先复述已确认的上一步，再展示下一步依据及两者如何衔接。",
    "density": "用户反馈文字过密时，每次呈现一个可核对的步骤，长任务按自然阶段拆分。",
    "symbol_source": "出现新术语、条件或符号时，指出它来自题干、教材还是当前的中间结果。",
    "transfer": "用户看懂但无法独立完成时，用只改动一个条件的同类题验证能否自主起步。",
    "visual_alignment": "需要比对对应项时，固定原有顺序并对齐标签，再展示各项的变化。",
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def package_files(archive, skill_name):
    result = {}
    seen = set()
    with zipfile.ZipFile(archive) as package:
        for member in package.infolist():
            path = PurePosixPath(member.filename)
            if (path.is_absolute() or not path.parts or path.parts[0] != skill_name
                    or ".." in path.parts or ":" in member.filename or "\\" in member.filename
                    or any(part.endswith((".", " ")) for part in path.parts)):
                raise ValueError("技能压缩包包含无效路径")
            if member.is_dir():
                continue
            name = path.as_posix()
            if name.lower() in seen or member.file_size > 5_000_000:
                raise ValueError("技能压缩包含重复文件或异常大小")
            if len(path.parts) < 2:
                raise ValueError(f"技能文件必须位于 {skill_name} 下")
            seen.add(name.lower())
            result[name] = package.read(member)
    if len(result) > 200 or sum(map(len, result.values())) > 20_000_000:
        raise ValueError("技能压缩包超出大小限制")
    if f"{skill_name}/SKILL.md" not in result or f"{skill_name}/scripts/validate.py" not in result:
        raise ValueError("缺少技能说明或验证脚本")
    return result


class Packages:
    def __init__(self, directory, skill_name):
        if not isinstance(skill_name, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", skill_name) or len(skill_name) > 64:
            raise ValueError("skill_name 必须由小写字母、数字和连字符组成，长度不超过 64")
        self.skill_name = skill_name
        self.directory = directory
        self.instructions = f"{skill_name}/SKILL.md"

    def seed(self, source):
        if source.is_file():
            package_files(source, self.skill_name)
            return self.store(source)
        if not source.is_dir():
            raise ValueError(f"缺少初始技能包：{source}")
        files = {}
        for file in source.rglob("*"):
            relative = file.relative_to(source)
            if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
                continue
            if file.is_symlink() or file.is_junction():
                raise ValueError(f"技能包必须使用普通路径：{relative}")
            if file.is_file() and file.suffix not in {".pyc", ".pyo"}:
                files[f"{self.skill_name}/{relative.as_posix()}"] = file.read_bytes()
        return self.pack(files)

    def archive(self, version):
        if len(version) != 64 or any(c not in "0123456789abcdef" for c in version):
            raise ValueError("无效技能版本")
        path = self.directory / (version + ".zip")
        if not path.is_file() or digest(path) != version:
            raise ValueError("技能包缺失或内容已改变")
        return path

    def store(self, source):
        version = digest(source)
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / (version + ".zip")
        if path.exists():
            self.archive(version)
        else:
            with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as temp:
                temp.write(source.read_bytes())
                temporary = Path(temp.name)
            try:
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
        return version

    def materialize(self, version):
        files = package_files(self.archive(version), self.skill_name)
        destination = self.directory / version
        if not destination.exists():
            with tempfile.TemporaryDirectory(dir=self.directory) as staging:
                stage = Path(staging) / "snapshot"
                stage.mkdir()
                for name, content in files.items():
                    target = stage / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(content)
                try:
                    stage.rename(destination)
                except OSError:
                    if not destination.exists():
                        raise
        actual = {p.relative_to(destination).as_posix(): p.read_bytes()
                  for p in destination.rglob("*") if p.is_file()}
        if actual != files:
            raise ValueError("技能快照与已验证压缩包不一致")
        return destination / self.skill_name

    def candidate(self, base, categories):
        files = package_files(self.archive(base), self.skill_name)
        name = self.instructions
        additions = ["\n\n## 教学反馈改进\n"]
        for category in sorted(set(categories)):
            marker = f"<!-- feedback:{category} -->"
            if marker not in files[name].decode("utf-8"):
                additions.append(f"\n{marker}\n- {RULES[category]}\n")
        if len(additions) == 1:
            raise ValueError("当前技能已经包含这些改进")
        files[name] += "".join(additions).encode("utf-8")
        return self.pack(files)

    def pack(self, files):
        self.directory.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.directory) as temp:
            archive = Path(temp) / "candidate.zip"
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as package:
                for filename, data in sorted(files.items()):
                    info = zipfile.ZipInfo(filename, date_time=(2020, 1, 1, 0, 0, 0))
                    package.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
            package_files(archive, self.skill_name)
            return self.store(archive)

    def validate(self, version, base=None):
        if base:
            old = package_files(self.archive(base), self.skill_name)
            new = package_files(self.archive(version), self.skill_name)
            if set(old) != set(new) or any(old[k] != new[k] for k in old if k != self.instructions):
                raise ValueError("候选版本只能调整教学说明")
        path = self.materialize(version)
        # Some MCP hosts enable Python safe-path mode. Explicitly add only
        # the verified package's script directory for validator-local imports.
        runner = ("import pathlib,runpy,sys; script=pathlib.Path(sys.argv[1]);"
                  "sys.path.insert(0,str(script.parent));sys.argv[:]=[str(script)];"
                  "runpy.run_path(str(script),run_name='__main__')")
        result = subprocess.run([sys.executable, "-B", "-c", runner, str(path / "scripts" / "validate.py")],
                                cwd=path, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=60,
                                env={**os.environ, "PYTHONUTF8": "1"})
        return {"passed": result.returncode == 0,
                "output": (result.stdout + result.stderr)[-12000:]}
