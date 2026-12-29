"""只安装离线核验过的插件文件，校验清单保留在项目外。"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import tempfile
import zipfile


SCRIPTS = Path("skills/project-memory/scripts")
MAX_PACKAGE = 8 * 1024 * 1024
MAX_FILE = 1024 * 1024
REQUIRED = {
    ".codex-plugin/plugin.json", "hooks/hooks.json", "hooks/start.py",
    "skills/project-memory/SKILL.md",
    *(f"{SCRIPTS.as_posix()}/{module}.py" for module in (
        "handoff", "onboard", "recall", "doctor", "host", "workspace", "lifecycle",
    )),
}


class Blocked(Exception):
    """操作未获核验。"""


def require(condition: object, message: str) -> None:
    if not condition:
        raise Blocked(message)


def sha(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def encode(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode()


def _unique(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        require(key not in result, "重复的配置字段")
        result[key] = value
    return result


def record(raw: bytes) -> dict:
    result = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    require(isinstance(result, dict), "记录结构无效")
    return result


def version_name(value: object) -> str:
    require(isinstance(value, str) and re.fullmatch(r"[0-9]{1,4}\.[0-9]{1,2}\.[0-9]{1,6}", value),
            "引擎版本须是发布包的三段数字")
    return str(value)


def checksum(value: object) -> str:
    require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value), "校验值必须为完整的 SHA-256")
    return str(value)


def plain(path: Path, *, directory: bool = False) -> None:
    info = path.lstat()
    require(not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            and (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
            and path.resolve(strict=True) == path.absolute(), "文件类型或路径异常，拒绝链接及重定向")


def read(path: Path, size: int = MAX_FILE) -> bytes:
    plain(path)
    require(path.stat().st_size <= size, "文件超过核验上限")
    with path.open("rb") as fp:
        data = fp.read(size + 1)
    require(len(data) <= size, "读取时文件已变化")
    return data


def home() -> Path:
    """开发入口只接入显式的独立配置。"""
    value = os.environ.get("CODEX_HOME", "")
    base = Path(value.removeprefix("\\\\?\\") if sys.platform == "win32" else value)
    require(base.is_absolute() and base.resolve() != (Path.home() / ".codex").resolve(),
            "请先选择独立的 CODEX_HOME，保留日常安装")
    plain(base, directory=True)
    require(not any(os.path.lexists(p / ".git") for p in (base, *base.parents)),
            "独立配置须在 Git 工作树外")
    directory = base / "project-memory-managed"
    if os.path.lexists(directory):
        plain(directory, directory=True)
    return directory


def tree(folder: Path) -> str:
    """逐字节核验整个运行目录，包括新增文件。"""
    hashes = {}
    total = 0
    stack = [folder]
    count = 0
    while stack:
        parent = stack.pop()
        plain(parent, directory=True)
        for entry in parent.iterdir():
            count += 1
            require(count <= 128, "运行目录文件过多")
            if entry.is_dir():
                stack.append(entry)
                continue
            content = read(entry)
            total += len(content)
            require(total <= MAX_PACKAGE, "运行目录过大")
            hashes[entry.relative_to(folder).as_posix()] = sha(content)
    return sha(encode(hashes))


@dataclass(frozen=True)
class Engine:
    version: str
    archive: str
    digest: str

    @classmethod
    def parse(cls, obj: object) -> Engine:
        if not isinstance(obj, dict) or set(obj) != {"version", "archive", "digest"}:
            raise Blocked("引擎信息无效")
        return cls(version_name(obj["version"]), checksum(obj["archive"]), checksum(obj["digest"]))

    @property
    def folder(self) -> Path:
        return home() / "versions" / self.version / "plugin"

    def verify(self) -> None:
        require(self == installed(self.version) and tree(self.folder) == self.digest,
                "已存版本的内容不符，停止加载")


def installed(version: str) -> Engine:
    folder = home() / "versions" / version_name(version)
    require(folder.is_dir(), "未找到指定版本，请先核验并导入发行包")
    plain(folder.parent, directory=True)
    plain(folder, directory=True)
    obj = Engine.parse(record(read(folder / "receipt.json", 1024)))
    require(obj.version == version, "引擎清单与目录不匹配")
    return obj


def unpack(archive: zipfile.ZipFile, folder: Path) -> str:
    """仅展开一个发行根目录内的标准引擎，不使用压缩包指定的落盘位置。"""
    entries = archive.infolist()
    require(0 < len(entries) <= 256 and sum(x.file_size for x in entries) <= MAX_PACKAGE, "安装包大小异常")
    roots = set()
    names = set()
    files = set()
    for entry in entries:
        path = PurePosixPath(entry.filename)
        key = path.as_posix().casefold()
        require(path.parts and entry.orig_filename == entry.filename
                and entry.filename == path.as_posix() + ("/" if entry.is_dir() else "")
                and not path.is_absolute() and ".." not in path.parts and key not in names
                and not any(c in entry.filename for c in "\\:\x00")
                and not stat.S_ISLNK(entry.external_attr >> 16), "安装包包含重复条目、链接或非法路径")
        names.add(key)
        roots.add(path.parts[0])
        if entry.is_dir() or path.parts[1:2] != ("plugin",):
            continue
        relative = "/".join(path.parts[2:])
        require(relative in REQUIRED or re.fullmatch(
            r"skills/project-memory/scripts/[a-z][a-z0-9_]{0,63}\.py", relative
        ), "运行包中存在未经支持的组件")
        require(entry.file_size <= MAX_FILE and len(files) < 64, "运行包文件超限")
        target = folder / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as fp:
            fp.write(archive.read(entry))
        files.add(relative)
    require(len(roots) == 1 and REQUIRED <= files, "发行目录不完整")
    manifest = record(read(folder / ".codex-plugin/plugin.json"))
    require(manifest.get("name") == "project-memory" and manifest.get("skills") == "./skills/"
            and manifest.get("hooks") == "./hooks/hooks.json", "发行包不属于支持的插件")
    return version_name(manifest.get("version"))


def stage(path: Path, expected: str) -> Engine:
    """校验通过后一次性登记，拒绝同号覆盖。"""
    import io

    raw = read(path.absolute(), MAX_PACKAGE)
    require(sha(raw) == checksum(expected.lower()), "安装包摘要不符，未导入")
    versions = home() / "versions"
    versions.mkdir(mode=0o700, parents=True, exist_ok=True)
    plain(versions, directory=True)
    with tempfile.TemporaryDirectory(prefix=".stage-", dir=versions) as temp:
        staged = Path(temp) / "build"
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            version = unpack(archive, staged / "plugin")
        engine = Engine(version, sha(raw), tree(staged / "plugin"))
        destination = versions / version
        if os.path.lexists(destination):
            require(installed(version) == engine, "同版本已存在其他构建，拒绝覆盖")
            engine.verify()
            return engine
        (staged / "receipt.json").write_bytes(encode(asdict(engine)))
        staged.rename(destination)
    return engine
