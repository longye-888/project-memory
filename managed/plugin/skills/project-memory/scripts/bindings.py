"""工作树选择记录、切换锁和正式入口身份。"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from functools import partial
import importlib
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile

from bundles import Blocked, Engine, checksum, encode, home, plain, read, record, require, sha, tree
from git_scope import git_scope
from directory_id import directory_ids, state_id


GATEWAY = Path(__file__).resolve().parents[3]
SELECTOR = "project-memory@project-memory-stable"
BRIDGE_ID = "project-memory-stable/project-memory/1.12.5"


def installed_gateway() -> Path:
    return home().parent / "plugins/cache" / BRIDGE_ID


def gateway_id() -> str:
    folder = installed_gateway()
    require(folder.is_dir(), "请先在当前 Codex 配置中安装固定入口")
    digest = tree(folder)
    if GATEWAY != folder:
        require(tree(GATEWAY) == digest, "本机固定入口与已审核的来源不一致")
    return digest


def physical(path: Path) -> Path:
    """同一目录使用磁盘拼写，不接受重定向。"""
    actual = path.resolve(strict=True)
    require(actual == path and actual.samefile(path), "不能确认工作树目录身份")
    return actual


def git(root: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("GIT_") or k in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM")}
    env.update(GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    return subprocess.check_output(
        ["git", "-c", "core.fsmonitor=false", *git_scope(), *args], cwd=root, env=env,
        stderr=subprocess.DEVNULL, timeout=8,
    ).decode().rstrip("\r\n")


def load_scripts(scripts: Path) -> None:
    """旧引擎在当前进程沿用同一工作树的 Git 目录许可。"""
    sys.path.insert(0, str(scripts))
    flags = git_scope()
    legacy_git = flags and scripts.parents[3].name in {"1.12.2", "2026.12.1", "2026.12.2"}
    legacy_id = os.name == "nt" and not (scripts / "directory_id.py").is_file()
    if legacy_git or legacy_id:
        workspace = importlib.import_module("workspace")
        require(workspace.__file__ and Path(workspace.__file__).resolve() == scripts / "workspace.py",
                "工作树模块来源不符")
        if legacy_git:
            setattr(workspace, "git_bytes", partial(workspace.git_bytes, *flags))
        if legacy_id:
            setattr(workspace, "identity", partial(state_id, workspace))


@dataclass(frozen=True)
class Choice:
    project: str
    serial: str
    gateway: str
    current: Engine
    previous: Engine | None

    @classmethod
    def parse(cls, raw: bytes, identity: str) -> Choice:
        value = record(raw)
        require(set(value) == {"project", "serial", "gateway", "current", "previous"}
                and value["project"] == identity and re.fullmatch("[a-f0-9]{32}", value["serial"]),
                "版本记录与工作树不符")
        previous = value["previous"]
        return cls(identity, value["serial"], checksum(value["gateway"]), Engine.parse(value["current"]),
                   None if previous is None else Engine.parse(previous))


@contextmanager
def _lease(file: Path, switching: bool):
    """系统关闭文件句柄时自动释放，锁文件可复用。"""
    if switching:
        try:
            with file.open("xb") as target:
                target.write(b"\0")
        except FileExistsError:
            pass
    plain(file)
    with file.open("rb") as stream:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                mode = fcntl.LOCK_EX if switching else fcntl.LOCK_SH
                fcntl.flock(stream, mode | fcntl.LOCK_NB)
        except OSError as exc:
            raise Blocked("工作树入口正在使用，请稍后重试") from exc
        yield


@dataclass(frozen=True)
class Project:
    root: Path
    identity: str
    directory: Path

    @classmethod
    def here(cls) -> Project:
        """只查当前位置及祖先；主仓和每个工作树分别绑定。"""
        cwd = physical(Path.cwd())
        base = next((p for p in (cwd, *cwd.parents) if os.path.lexists(p / ".git")), None)
        if base is None:
            raise Blocked("请在 Git 工作树内运行")
        marker = base / ".git"
        plain(marker, directory=marker.is_dir())
        root, gitdir = git(base, "rev-parse", "--show-toplevel", "--absolute-git-dir").splitlines()
        require(physical(Path(root)) == base and base.samefile(root), "工作树根目录不匹配")
        path = physical(Path(gitdir))
        plain(path, directory=True)
        git_ids, root_ids = directory_ids(path), directory_ids(base)
        keys = [sha(encode([str(base), str(path), *g, *r])) for g, r in zip(git_ids, root_ids)]
        directory = home() / "projects"
        if os.path.lexists(directory):
            plain(directory, directory=True)
        matches = [k for k in keys if os.path.lexists(directory / (k + ".json"))]
        require(len(matches) <= 1, "同一工作树存在两套绑定，暂停读写，不能自动选择或合并")
        return cls(base, matches[0] if matches else keys[0], directory)

    @property
    def pin(self) -> Path:
        return self.directory / (self.identity + ".json")

    def choice(self) -> Choice | None:
        if not os.path.lexists(self.pin):
            return None
        return Choice.parse(read(self.pin, 4096), self.identity)

    def lease(self, *, switching: bool = False):
        if switching:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            plain(self.directory, directory=True)
        return _lease(self.pin.with_suffix(".lock"), switching)

    def commit(self, old: Choice | None, gateway: str, engine: Engine,
               previous: Engine | None, validate: Callable[[], None]) -> None:
        """切换只替换本机指针。保留上一个可供核验的版本。"""
        choice = Choice(self.identity, secrets.token_hex(16), gateway, engine, previous)
        with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as fp:
            temporary = Path(fp.name)
            try:
                fp.write(encode(asdict(choice)))
                fp.flush()
                os.fsync(fp.fileno())
                fp.close()
                require(self.choice() == old and Project.here() == self, "现场已改变，请重新预览")
                validate()
                os.replace(temporary, self.pin)
            finally:
                temporary.unlink(missing_ok=True)
