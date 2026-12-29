"""项目接手盘点与一次性变更确认。"""

import argparse
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

from recall import active_reference, evidence, git, index, read_index, require_sources, revisions

from workspace import INDEX, LEGACY, LIMIT, STATE, check_path, exclusive, existing, index_path

MEMORY = LEGACY.name


def document(name: str) -> bool:
    path = Path(name)
    return (path.suffix.lower() in {".md", ".rst", ".txt"}
            and (path.parts[0] in {"docs", "doc"}
                 or (len(path.parts) == 1 and path.stem.lower() in {"readme", "changelog", "decisions"}))
            and path.name.lower() not in {"agents.md", "claude.md", "skill.md", MEMORY.lower()}
            and all(not part.startswith(".") for part in path.parts))


def files() -> list[str]:
    return [n for n in git("ls-files", "-z").split("\0") if n]


def inspect_docs(paths: list[str]) -> None:
    """只返回状态词位置，不摘录文档正文。"""
    pattern = re.compile(r"\b(future|planned|pending|deprecated|proposal)\b|待实现|计划中|已废弃|拟议", re.I)
    for name in paths:
        try:
            path = check_path(name)
            if not path.is_file() or path.stat().st_size > LIMIT:
                continue
            text = path.read_text(encoding="utf-8-sig")
        except (ValueError, OSError):
            continue
        hits = [i for i, line in enumerate(text.splitlines(), 1) if pattern.search(line)]
        if hits:
            print("状态待对照实现与测试", name, "行", hits[:6])


def assess(focus: str) -> None:
    """只盘点 Git 路径，不把文件存在视作事实已核实。"""
    names = files()
    memory = index_path()
    count = len(index(read_index(memory))) if memory.exists() else None
    print("只读评估", Path.cwd(), "跟踪文件", len(names),
          "索引", "未启用" if count is None else f"{count} 条，保留")
    if existing(STATE):
        print("检测到本地交接配置。请用 handoff.py status 确认当前范围。")
    groups = {"决策与发布": [], "说明": [], "测试": [], "实现": []}
    for name in names:
        low = name.casefold()
        if re.search(r"(^|/)(adr|decisions?|releases?|changelog|policy|变更记录|决策)([./_-]|$)", low):
            groups["决策与发布"].append(name)
        elif document(name):
            groups["说明"].append(name)
        elif re.search(r"(^|/)(tests?/|test_|spec/)|[._](test|spec)\.", low):
            groups["测试"].append(name)
        elif Path(name).suffix.lower() in {".py", ".rs", ".go", ".ts", ".js", ".cpp", ".c", ".java", ".cs"}:
            groups["实现"].append(name)
    for kind, paths in groups.items():
        subset = [p for p in paths if focus.casefold() in p.casefold()]
        print(kind, len(paths), "匹配", len(subset), json.dumps(subset[:6], ensure_ascii=False))
    if groups["决策与发布"]:
        print("核查批准状态、生效范围和后续撤销。候选入口",
              json.dumps(groups["决策与发布"][:6], ensure_ascii=False))
    if focus:
        inspect_docs([p for p in groups["说明"] if focus.casefold() in p.casefold()][:6])
    if not any(focus.casefold() in n.casefold() for n in groups["说明"]):
        print("未定位同名说明，先查其他入口，不自动建文档。")
    else:
        print("优先复用已有说明，对照实现和测试检查过期描述。")
    print("建议先观察。确认目标和写入边界前不修改任何文件。")


def snapshot() -> str:
    return git("rev-parse", "--revs-only", "HEAD").strip() or "unborn"


def prepare(request: dict) -> tuple[Path, bytes, bytes] | None:
    """仅允许一处已跟踪文档的唯一片段替换。"""
    edit = request.get("document")
    if edit is None:
        return None
    if not isinstance(edit, dict) or set(edit) != {"path", "before", "after"}:
        raise ValueError("文档参数错误")
    name, before, after = (edit[k] for k in ("path", "before", "after"))
    if not all(isinstance(x, str) and x.strip() for x in (name, before, after)):
        raise ValueError("路径或片段为空")
    path = check_path(name)
    if (not document(name) or name not in files() or not path.is_file()
            or path.stat().st_nlink != 1 or path.stat().st_size > LIMIT):
        raise ValueError("只允许已有普通项目文档")
    if git("status", "--porcelain", "--", ":(literal)" + name):
        raise ValueError("目标文档有未提交修改")
    old = path.read_bytes()
    sep = "\r\n" if b"\r\n" in old else "\n"
    before, after = [s.replace("\r\n", "\n").replace("\n", sep) for s in (before, after)]
    text = old.decode("utf8")
    if text.count(before) != 1 or before == after or "\0" in text + after:
        raise ValueError("原文不唯一、无变化或含二进制数据")
    updated = text.replace(before, after)
    if text.splitlines() == updated.splitlines():
        raise ValueError("仅换行差异无法安全预览")
    return path, old, updated.encode("utf8")


def replace_doc(path: Path, old: bytes, new: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temp = Path(file.name)
        try:
            file.write(new)
            file.close()
            if check_path(path.as_posix()).read_bytes() != old:
                raise ValueError("文档已变")
            temp.chmod(stat.S_IMODE(path.stat().st_mode))
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def change(request: dict, approval: str | None) -> None:
    if not isinstance(request, dict) or set(request) - {"document", "index", "source_keys"}:
        raise ValueError("仅支持 document、index 和 source_keys")
    doc = prepare(request)
    memory = index_path()
    content = request.get("index")
    sources = {}
    if "source_keys" in request and content is None:
        raise ValueError("指定原件键须同时提供新索引")
    if content is not None:
        if not isinstance(content, str) or existing(LEGACY) or existing(memory) or MEMORY in files():
            raise ValueError("仅可新建索引，不能覆盖已有或已跟踪索引")
        entries = index(content)
        require_sources(entries, request.get("source_keys", []))
        for key, (cue, claim, ref) in entries.items():
            if doc and ref.split(":")[1:2] == [doc[0].as_posix()]:
                raise ValueError("变更中的文档不可作锚点，待提交后再引用")
            evidence(ref)
            _, name, _ = active_reference(ref).split(":")
            if revisions(ref, cue, key if claim == "@source" else ""):
                raise ValueError("存在后续决策变动，请复核后引用现行版本")
            source = check_path(name)
            if source.stat().st_size > LIMIT:
                raise ValueError("引用文件过大，请改用简短原件")
            sources[name] = hashlib.sha256(source.read_bytes()).hexdigest()
    if not doc and content is None:
        raise ValueError("没有申请变更")
    revision = snapshot()
    material = [str(Path.cwd()), revision, request, doc[1].hex() if doc else None]
    if sources:
        material.append(sources)
    token = hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()[:20]
    if approval is None:
        if doc:
            path, old, new = doc
            print("\n".join(difflib.unified_diff(old.decode().splitlines(), new.decode().splitlines(),
                                                str(path), str(path), lineterm="")))
        if content is not None:
            print("新建本地", INDEX.as_posix(), "\n" + content)
        print("等待用户确认，无写入。计划编号", token)
        return
    if approval != token:
        raise ValueError("未确认此计划或现场变化，请重新预览")
    created = False
    try:
        if content is not None:
            with exclusive():
                if index_path() != INDEX:
                    raise ValueError("索引位置已改变")
                with memory.open("xb") as stream:
                    created = True
                    stream.write(content.encode("utf8"))
        if doc:
            replace_doc(*doc)
    except (OSError, ValueError):
        if (created and content is not None and not memory.is_symlink()
                and memory.read_bytes() == content.encode("utf8")):
            memory.unlink()
        raise
    print("已执行", token, "未暂存、未提交。")
    if doc:
        print("更新", doc[0])
    if content is not None:
        print("新建", INDEX.as_posix())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["assess", "preview", "apply"])
    parser.add_argument("--focus", default="")
    parser.add_argument("--approved")
    args = parser.parse_args()
    if not (Path.cwd() / ".git").exists() or Path(git("rev-parse", "--show-toplevel").strip()).resolve() != Path.cwd():
        raise ValueError("仅支持 Git 工作树。请从仓库根目录运行")
    if args.action == "assess":
        assess(args.focus)
        return
    if (args.action == "apply") != bool(args.approved):
        parser.error("仅 apply 需要已确认的计划编号")
    body = sys.stdin.buffer.read(16385)
    if len(body) > 16384:
        raise ValueError("请求超过 16 KiB")
    change(json.loads(body.decode("utf-8-sig")), args.approved)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"暂停初始化 · {exc}")
