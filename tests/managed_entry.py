"""版本管理集成验证，只使用临时宿主和自建工作树。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile


ROOT = Path(__file__).resolve().parents[1]
MANAGED = ROOT / "managed"
SCRIPTS = Path("skills/project-memory/scripts")
PYTHON = [sys.executable, "-B", "-X", "utf8"]
ADMIN = [*PYTHON, "-I", str(MANAGED / "pm.py"), "--json"]
SELECTOR = "project-memory@project-memory-stable"
SECRET = "TEMPORARY_BODY_93_秘密"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(folder: Path) -> dict[str, str]:
    return {p.relative_to(folder).as_posix(): sha(p) for p in folder.rglob("*") if p.is_file()}


def fixture(target: Path, old: bool, extra: str = "") -> tuple[Path, str]:
    """无历史包时，用受限的读取器覆盖边界。"""
    with zipfile.ZipFile(target, "w") as bundle:
        for file in sorted((ROOT / "plugin").rglob("*")):
            if not file.is_file() or "__pycache__" in file.parts:
                continue
            data = file.read_bytes()
            if old and file.name == "plugin.json":
                data = json.dumps(dict(json.loads(data), version="0.1.0")).encode()
            if old and file.name == "handoff.py":
                data = data.replace(b"(1, 2, 3, 4, 5, 6, 7, 8, 9)", b"(1, 2, 3, 4)")
            bundle.writestr("build/" + file.relative_to(ROOT).as_posix(), data)
        if extra:
            bundle.writestr(extra, b"test")
    return target, sha(target)


def options() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", default=shutil.which("codex"), help="明确指定本机 Codex 可执行文件")
    parser.add_argument("--old", nargs=2, metavar=("ZIP", "SHA256"))
    parser.add_argument("--current", nargs=2, metavar=("ZIP", "SHA256"))
    parser.add_argument("--old-reads-9", action="store_true", help="旧包应兼容格式 9，例如 1.12.2")
    args = parser.parse_args()
    if args.old_reads_9 and not args.old:
        parser.error("默认的受限读取器不支持格式 9")
    if not __debug__ or not args.cli or bool(args.old) != bool(args.current):
        parser.error("请启用断言、指定本机 CLI，两个版本均提供发布包和校验值，或均使用夹具")
    return args


class Lab:
    def __init__(self, root: Path, args: argparse.Namespace):
        self.root = root
        self.old_reads_9 = args.old_reads_9
        self.home = root / "profile"
        self.home.mkdir()
        self.registry = self.home / "project-memory-managed"
        self.installed = self.home / "plugins/cache/project-memory-stable/project-memory/1.12.3"
        self.scripts = self.installed / SCRIPTS
        self.entry = self.scripts / "handoff.py"
        self.cli = Path(args.cli).resolve(strict=True)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "CODEX_"))}
        self.env.update(CODEX_HOME=str(self.home), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        GIT_TERMINAL_PROMPT="0", PATH=str(self.cli.parent) + os.pathsep + self.env["PATH"])
        if args.old:
            self.first = Path(args.old[0]).resolve(), args.old[1]
            self.second = Path(args.current[0]).resolve(), args.current[1]
        else:
            self.first = fixture(root / "earlier.zip", True)
            self.second = fixture(root / "current.zip", False)
        self.a = self.repository("模拟 工程")
        self.b = self.repository("desk")
        print(self.run(self.root, self.cli, "--version"), flush=True)
        self.run(MANAGED, self.cli, "plugin", "marketplace", "add", ".")
        self.run(self.root, self.cli, "plugin", "add", SELECTOR)
        assert snapshot(self.installed) == snapshot(MANAGED / "plugin")
        self.launcher = snapshot(self.installed)
        self.config = sha(self.home / "config.toml")
        self.old = self.stage(*self.first)["version"]
        self.current = self.stage(*self.second)["version"]
        assert self.old != self.current
        print("安装入口和导入通过", self.old, "→", self.current,
              "原始包" if args.old else "受限读取夹具", flush=True)

    def run(self, cwd: Path, *args, fail=False, env=None, stdin=None) -> str:
        config = self.env if env is None else env
        assert Path(config["CODEX_HOME"]).resolve() == self.home
        assert cwd.resolve().is_relative_to(self.root) or cwd == MANAGED
        result = subprocess.run(args, cwd=cwd, env=config, input=stdin, encoding="utf8",
                                capture_output=True, timeout=45)
        if bool(result.returncode) != fail:
            raise AssertionError((args[:6], result.returncode, result.stdout[:400], result.stderr[:600]))
        if fail:
            assert not result.stdout.startswith("Traceback") and "Traceback" not in result.stderr, result.stderr
            return result.stdout + result.stderr
        return result.stdout.strip()

    def repository(self, name: str) -> Path:
        project = self.root / name
        (project / "src").mkdir(parents=True)
        (project / "facts.txt").write_bytes(b"The limit is 8.\n")
        self.run(project, "git", "init", "-q", "-b", "main")
        self.run(project, "git", "add", "facts.txt")
        self.run(project, "git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "-qm", "test: baseline")
        return project

    def admin(self, project: Path, *args) -> dict:
        raw = self.run(project, *ADMIN, *args)
        assert SECRET not in raw and "HANDOFF_" not in raw
        return json.loads(raw)

    def refused(self, project: Path, *args) -> str:
        before = snapshot(self.registry / "projects")
        data = snapshot(project / ".project-memory")
        result = self.run(project, *ADMIN, *args, fail=True)
        assert SECRET not in result and "HANDOFF_" not in result and "未" in result
        assert before == snapshot(self.registry / "projects") and data == snapshot(project / ".project-memory")
        return result

    def stage(self, path: Path, sha256: str) -> dict:
        return self.admin(self.root, "stage", path, "--sha256", sha256)

    def change(self, project: Path, *args) -> dict:
        data = snapshot(project / ".project-memory")
        before = snapshot(self.registry / "projects")
        preview = self.admin(project, *args)
        assert before == snapshot(self.registry / "projects") and data == snapshot(project / ".project-memory")
        result = self.admin(project, *args, "--approved", preview["plan"])
        assert data == snapshot(project / ".project-memory")
        assert result["applied"] and result["current"] == preview["target"]
        assert Path(result["entry"]) == self.entry
        return result

    def hand(self, project: Path, *args, fail=False) -> str:
        return self.run(project, *PYTHON, self.entry, *args, fail=fail)

    def edit(self, project: Path, *args) -> str:
        base = self.hand(project, "status").splitlines()[0].split()[-1]
        return self.hand(project, *args, "--base", base)

    def enable(self, project: Path) -> None:
        plan = self.hand(project, "plan").split()[-1]
        self.hand(project, "enable", "--approved", plan)

    def save(self, project: Path, name: str, value: str) -> None:
        self.edit(project, "save", name, "--goal", "HANDOFF_" + value, "--done", "checked",
                  "--pending", "calibrate", "--next", "review", "--ref", "facts.txt:1")

    def resume(self, project: Path, name: str) -> str:
        return self.hand(project, "resume", name, "--evidence")

    def start(self, project: Path, source="startup", **fields) -> str:
        event = {"hook_event_name": "SessionStart", "cwd": str(project), "source": source, **fields}
        manifest = self.installed / "hooks/hooks.json"
        assert sha(manifest) == self.launcher["hooks/hooks.json"]
        hook = json.loads(manifest.read_bytes())["hooks"]["SessionStart"][0]["hooks"][0]
        command = hook["commandWindows" if os.name == "nt" else "command"]
        reply = subprocess.run(command, cwd=project, env=dict(self.env, PLUGIN_ROOT=str(self.installed)),
                               input=json.dumps(event), encoding="utf8", capture_output=True, check=True,
                               shell=True, timeout=hook["timeout"])
        assert not reply.stderr and SECRET not in reply.stdout
        if not reply.stdout:
            return ""
        output = json.loads(reply.stdout)["hookSpecificOutput"]
        assert output["hookEventName"] == "SessionStart"
        assert SECRET not in output["additionalContext"] and "HANDOFF_" not in output["additionalContext"]
        return output["additionalContext"]

    def frozen(self) -> None:
        assert self.launcher == snapshot(self.installed) and self.config == sha(self.home / "config.toml")
        for project in (self.a, self.b):
            assert not self.run(project, "git", "status", "--porcelain")
