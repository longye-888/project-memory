"""查找交接原文的现行位置，不推断业务效力。"""

from functools import lru_cache
from pathlib import Path
import re
import subprocess

from workspace import LEGACY, check_path, digest, git, plain


MAX_SOURCE = 2 * 1024 * 1024
HANDOFF_LINES = 24


def source_path(name: str) -> Path:
    path = check_path(name)
    if (any(x.startswith(".") for x in path.parts) or path.name.casefold() == LEGACY.name.casefold()
            or not plain(path) or path.stat().st_size > MAX_SOURCE):
        raise ValueError("原件须为 2 MiB 以内的工作区普通文本")
    return path


def check_ranges(refs) -> None:
    """交接各段共用行数上限，重叠部分按展示次数计算。"""
    if not 1 <= len(refs) <= 6 or any(len(loc) > 512 for loc in refs):
        raise ValueError("请引用 1 到 6 段证据，每个位置限 512 字符")
    total = 0
    for loc in refs:
        first, last = map(int, loc.rsplit(":", 1)[1].split("-"))
        if not 1 <= first <= last or last - first >= HANDOFF_LINES:
            raise ValueError(f"交接证据单段限 {HANDOFF_LINES} 行，请缩短 {loc}")
        total += last - first + 1
    if total > 72:
        raise ValueError(f"交接证据共 {total} 行，合计限 72 行，请缩短引用")


def excerpt(raw: bytes, span: str, limit: int = 12) -> str:
    lines = raw.decode("utf-8-sig").splitlines()
    first, last = map(int, span.split("-"))
    if b"\0" in raw or not 1 <= first <= last <= len(lines) or last - first >= limit:
        raise ValueError(f"请核对文本和引用行号，文件共 {len(lines)} 行，单段限 {limit} 行")
    snippet = "\n".join(lines[first - 1:last])
    if not snippet.strip() or len(snippet) > 1500:
        raise ValueError("证据为空或超过 1500 字符")
    return snippet


def source(loc: str, limit: int = 12) -> tuple[str, str]:
    """校验行区间，同时绑定原件全文。"""
    name, span = loc.rsplit(":", 1)
    raw = source_path(name).read_bytes()
    return digest(raw), excerpt(raw, span, limit)


@lru_cache(maxsize=6)
def recorded(sha: str, name: str, expected: str) -> bytes:
    """历史文件必须与交接时的工作区内容相符。"""
    if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", sha):
        raise ValueError("缺少提交号")
    spec = sha + ":" + name
    if int(git("cat-file", "-s", spec, timeout=2)) > MAX_SOURCE:
        raise ValueError("历史文件过大")
    data = git("cat-file", "blob", spec, timeout=2).encode("utf8")
    if digest(data) != expected:
        if b"\r" in data or digest(data.replace(b"\n", b"\r\n")) != expected:
            raise ValueError("未找到保存时的原件")
    return data


def locate(sha: str, refs: dict, unchanged: dict) -> dict[str, str]:
    """只定位同一文件内唯一、逐行相同的片段。"""
    matches = {}
    for loc, expected in refs.items():
        try:
            name, span = loc.rsplit(":", 1)
            raw = source_path(name).read_bytes()
            if b"\0" in raw:
                continue
            if loc in unchanged:
                if digest(raw) != expected:
                    continue
                text = unchanged[loc]
            else:
                text = excerpt(recorded(sha, name, expected), span, HANDOFF_LINES)
            content = "\n" + "\n".join(raw.decode("utf-8-sig").splitlines()) + "\n"
            needle = "\n" + text + "\n"
            start = content.find(needle)
            if start < 0 or start != content.rfind(needle):
                continue
            first = 1 + content.count("\n", 0, start)
            last = first + text.count("\n")
            matches[loc] = f"{name}:{first}-{last}"
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
    return matches
