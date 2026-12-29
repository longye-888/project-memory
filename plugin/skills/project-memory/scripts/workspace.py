"""当前 Git 工作区的只读边界与本地存储。"""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from git_scope import git_scope


STORE = Path(".project-memory")
STATE = STORE / "state.json"
INDEX = STORE / "PROJECT_MEMORY.md"
LEGACY = Path(INDEX.name)
IGNORE = STORE / ".gitignore"
LIMIT = 256 * 1024


def git(*args: str, timeout: float = 12, data: bytes | None = None) -> str:
    return git_bytes(*args, timeout=timeout, data=data).decode("utf-8")


def git_bytes(*args: str, timeout: float = 12, data: bytes | None = None) -> bytes:
    env = os.environ.copy()
    for key in list(env):
        if key.startswith(("GIT_CONFIG_", "GIT_TRACE")) or key in {
            "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX",
            "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE",
            "GIT_LITERAL_PATHSPECS", "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS",
        }:
            if key not in {"GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_SYSTEM"}:
                env.pop(key, None)
    env.update(GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1",
               GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    return subprocess.check_output(["git", "-c", "core.fsmonitor=false", *git_scope(), *args], env=env,
                                   input=data, stderr=subprocess.PIPE, timeout=timeout)


def digest(value) -> str:
    if not isinstance(value, bytes):
        value = json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf8")
    return hashlib.sha256(value).hexdigest()


def existing(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def plain(path: Path, *, folder: bool = False) -> bool:
    if path.is_symlink() or path.resolve() != path.absolute():
        return False
    return path.is_dir() if folder else path.is_file() and path.stat().st_nlink == 1


def check_path(name: str) -> Path:
    """限本工作区内无链接、无嵌套仓库的普通路径。"""
    path = Path(name)
    if (not re.fullmatch(r"[\w ./()@+,\[\]\-]+", name) or path.is_absolute() or path.drive
            or path.as_posix() != name or any(
                part.endswith((" ", ".")) or part.casefold() in {".", "..", ".git", ".project-memory"}
                for part in path.parts)):
        raise ValueError("无效的工作区相对路径")
    for part in [path, *path.parents]:
        if part.is_symlink() or (part != Path(".") and existing(part / ".git")):
            raise ValueError("路径包含链接或嵌套工作区")
    if path.resolve() != Path.cwd() / path:
        raise ValueError("路径越界")
    return path


def root() -> Path:
    base = Path(git("rev-parse", "--show-toplevel").rstrip("\r\n")).resolve()
    if (not Path.cwd().is_relative_to(base) or not (base / ".git").exists()
            or (base / ".git").is_symlink()):
        raise ValueError("无法确认当前工作区")
    return base


def identity() -> str:
    """授权只在原工作树生效。"""
    gitdir = Path(git("rev-parse", "--absolute-git-dir").rstrip("\r\n")).resolve()
    marker = gitdir.stat()
    return digest([str(Path.cwd()), str(gitdir), marker.st_dev, marker.st_ino])


def private_store(create: bool = False) -> None:
    """拒绝已入库、路径重定向和未隔离的状态。"""
    if git("ls-files", "-z", "--", ":(icase,literal).project-memory"):
        raise ValueError("本地记忆目录已有跟踪文件，先检查项目")
    if not existing(STORE):
        if not create:
            return
        STORE.mkdir(mode=0o700)
        with IGNORE.open("xb") as fp:
            fp.write(b"*\n")
    if (not plain(STORE, folder=True) or not plain(IGNORE) or IGNORE.stat().st_size > 3
            or IGNORE.read_bytes() not in {b"*\n", b"*\r\n"}):
        raise ValueError("本地目录冲突，保留现场")
    for path in (STATE, INDEX):
        if existing(path) and not plain(path):
            raise ValueError("本地文件不可为链接或非常规文件")
    paths = [str(path) for path in (STATE, INDEX, IGNORE)]
    ignored = git("check-ignore", "--no-index", "--", *paths).splitlines()
    if len(ignored) != len(paths):
        raise ValueError("无法确认本地数据已排除在普通暂存之外")


def index_path() -> Path:
    if existing(LEGACY):
        if existing(INDEX):
            raise ValueError("存在两份索引，请先核实原件")
        return LEGACY
    private_store()
    return INDEX


@contextmanager
def exclusive():
    """互斥写入。异常退出遗留锁时保留现场。"""
    private_store(create=True)
    lock = STORE / "write.lock"
    try:
        stream = lock.open("xb")
    except FileExistsError as exc:
        raise ValueError("工作区正在写入，确认写入者已退出后再处理遗留锁") from exc
    try:
        with stream:
            stream.write(str(os.getpid()).encode())
        yield
    finally:
        lock.unlink(missing_ok=True)


def replace_local(path: Path, data: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=STORE, delete=False) as fp:
        tmp = Path(fp.name)
        try:
            fp.write(data)
            fp.flush()
            os.fsync(fp.fileno())
            fp.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
