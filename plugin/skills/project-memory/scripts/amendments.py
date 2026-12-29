"""在有界的版本范围内检查后续材料，包括已轮转的文档。"""

from functools import lru_cache
import re

from workspace import LEGACY, check_path, existing, git, git_bytes, plain


POLICIES = {"AGENTS.md", "CLAUDE.md", "README.md", "CHANGELOG", "CHANGELOG.md",
            "DECISIONS.md", "POLICY.md", "决策.md", "变更记录.md"}
DECISIONS = ("docs/decisions/", "docs/adr/", "docs/releases/")
SUFFIXES = (".md", ".rst", ".txt", ".adoc")
DOCS = (tuple(":(top,glob,icase)**/*" + ext for ext in SUFFIXES)
        + tuple(":(top,literal)" + name for name in sorted(POLICIES))
        + (":(exclude,top,literal)" + LEGACY.name,))
DELTA = ("--raw", "--no-ext-diff", "--no-textconv", "--no-abbrev", "--no-renames", "-z")
FILE_LIMIT = 2 * 1024 * 1024
READ_LIMIT = 8 * 1024 * 1024


@lru_cache(maxsize=1)
def local_delta() -> tuple[str, frozenset[str]]:
    raw = git("diff", "--cached", *DELTA, "HEAD", "--", *DOCS)
    raw += git("diff", *DELTA, "--", *DOCS)
    new = git("ls-files", "--others", "--exclude-standard", "-z", "--", *DOCS)
    return raw, frozenset(p for p in new.split("\0") if p)


def versions(sha: str) -> tuple[dict[str, set[str]], bool]:
    """同一文档被覆盖或删除时保留中间版本。"""
    local, names = local_delta()
    raw = git("log", "--format=", "--no-show-signature", "--max-count=65", "--full-history",
              "--diff-merges=first-parent", *DELTA, sha + "..HEAD", "--", *DOCS, timeout=4)
    fields = (raw + local).rstrip("\0").split("\0") if raw or local else []
    if len(fields) % 2:
        raise ValueError("无法分辨文档变动")
    paths = {n: set() for n in sorted(names)}
    for meta, name in zip(fields[:128:2], fields[1:128:2]):
        _, _, old, new, _ = meta.split()
        ids = paths.setdefault(name, set())
        for oid in (old, new):
            if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", oid):
                raise ValueError("无法核实文档版本")
            if oid.strip("0"):
                ids.add(oid)
    return paths, len(fields) > 128 or len(paths) > 32


def archived(ids: list[str], remaining: int) -> dict[str, bytes]:
    """只批量读取限额内的普通 Git 文件。"""
    if not ids:
        return {}
    request = ("\n".join(ids) + "\n").encode("ascii")
    rows = git("cat-file", "--batch-check", data=request, timeout=4).splitlines()
    sizes = {}
    for oid, row in zip(ids, rows):
        fields = row.split()
        if len(fields) != 3 or fields[:2] != [oid, "blob"]:
            continue
        size = int(fields[2])
        if 0 <= size <= min(FILE_LIMIT, remaining):
            sizes[oid] = size
            remaining -= size
    if not sizes:
        return {}
    query = ("\n".join(sizes) + "\n").encode("ascii")
    output = git_bytes("cat-file", "--batch", data=query, timeout=5)
    chunks = {}
    offset = 0
    for oid, size in sizes.items():
        header = f"{oid} blob {size}\n".encode("ascii")
        if not output.startswith(header, offset):
            raise ValueError("无法核对历史文档")
        start = offset + len(header)
        end = start + size
        if output[end:end + 1] != b"\n":
            raise ValueError("历史文档内容不全")
        chunks[oid] = output[start:end]
        offset = end + 1
    return chunks


def folded(data: bytes) -> bytes:
    if b"\0" in data:
        raise ValueError("文档不是文本")
    return data.decode("utf-8-sig").casefold().encode("utf8")


@lru_cache(maxsize=8)
def documents(sha: str) -> tuple[dict[str, tuple[bytes, ...]], tuple[str, ...]]:
    """无法完整检查的候选进入待核清单。"""
    paths, overflow = versions(sha)
    pending = ["文档变动超过核查范围"] if overflow else []
    current = {}
    remaining = READ_LIMIT
    selected = sorted(paths)[:32]
    for name in selected:
        try:
            path = check_path(name)
            if not existing(path):
                continue
            if not plain(path):
                raise ValueError()
            with path.open("rb") as fp:
                raw = fp.read(min(remaining, FILE_LIMIT) + 1)
            if len(raw) > min(FILE_LIMIT, remaining):
                raise ValueError()
            remaining -= len(raw)
            current[name] = folded(raw)
        except (ValueError, OSError):
            pending.append(name)
    blobs = archived(sorted({oid for name in selected for oid in paths[name]}), remaining)
    content = {}
    for name in selected:
        try:
            values = [folded(blobs[oid]) for oid in paths[name]]
            if name in current:
                values.append(current[name])
            content[name] = tuple(dict.fromkeys(values))
        except (KeyError, ValueError):
            pending.append(name)
    return content, tuple(pending)


def later(sha: str, source: str, words: set[str]) -> tuple[str, ...]:
    content, pending = documents(sha)
    terms = [w.encode("utf8") for w in words]
    hits = list(pending)
    for name, texts in content.items():
        if (name == source or name in POLICIES or name.startswith(DECISIONS)
                or any(term in text for text in texts for term in terms)):
            hits.append(name)
    if not source.casefold().endswith(SUFFIXES) and source not in POLICIES:
        spec = ":(top,literal)" + source
        if (git("log", "-1", "--format=%H", "--no-show-signature", sha + "..HEAD", "--", spec)
                or git("diff", "--cached", "--name-only", "HEAD", "--", spec)
                or git("diff", "--name-only", "--", spec)):
            hits.append(source)
    return tuple(dict.fromkeys(hits))
