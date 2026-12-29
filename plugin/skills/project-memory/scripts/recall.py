"""只读项目索引与 Git 原件。"""

import argparse
import os
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
import re
import subprocess
import sys

from amendments import DECISIONS, DOCS, POLICIES, DELTA, READ_LIMIT, archived, later
from workspace import INDEX, LEGACY, check_path, existing, git, index_path, plain, root as project_root


def read_index(path: Path) -> str:
    """有界读取 UTF-8 索引，兼容 Windows 字节序标记。"""
    if not plain(path):
        raise ValueError("项目索引必须是普通文件")
    with path.open(encoding="utf-8-sig") as stream:
        return stream.read(1201)


def index(body: str) -> dict[str, tuple[str, str, str]]:
    lines = body.splitlines()
    if not lines or lines[0] != "# Project Memory" or len(body) > 1200:
        raise ValueError("标题错误或索引超限")
    entries: dict[str, tuple[str, str, str]] = {}
    for line in lines[1:]:
        if not line.strip():
            continue
        if not line.startswith("- "):
            raise ValueError("条目格式错误")
        key, cue, claim, ref = line[2:].split(" | ")
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", key) or key in entries:
            raise ValueError("键名错误或重复")
        if not cue.strip() or not claim.strip() or len(entries) >= 8:
            raise ValueError("空条目或条目超限")
        entries[key] = cue, claim, ref
    return entries


def require_sources(entries: dict[str, tuple[str, str, str]], keys: list[str]) -> None:
    """指定键只允许引用原件。"""
    if not isinstance(keys, list) or not all(isinstance(key, str) for key in keys):
        raise ValueError("原件模式须提供键名列表")
    for key in keys:
        if key not in entries or entries[key][1] != "@source":
            raise ValueError("指定键必须存在，且结论栏只能为 @source")


class ExpiredReference(ValueError):
    """索引期限已过。"""


def active_reference(ref: str) -> str:
    """有明确截止时刻的条目到期后不再沿用。"""
    source, marker, expiry = ref.partition(";until=")
    if marker:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", expiry):
            raise ValueError("期限必须为 UTC 时刻 YYYY-MM-DDTHH:MM:SSZ")
        if datetime.now(timezone.utc) >= datetime.fromisoformat(expiry[:-1] + "+00:00"):
            raise ExpiredReference("已到期，重新核查，不自动续期")
    return source


@lru_cache(maxsize=8)
def committed(sha: str) -> None:
    """引用提交须在当前版本的祖先链上。"""
    git("merge-base", "--is-ancestor", sha, "HEAD")


def evidence(ref: str) -> str:
    sha, name, span = active_reference(ref).split(":")
    if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", sha):
        raise ValueError("缺少完整提交号")
    path = check_path(name)
    if name.casefold() == LEGACY.name.casefold():
        raise ValueError("原件路径无效")
    start, end = map(int, span.split("-"))
    committed(sha)
    if int(git("cat-file", "-s", f"{sha}:{name}")) > 2 * 1024 * 1024:
        raise ValueError("原件超过 2 MiB")
    lines = git("cat-file", "blob", f"{sha}:{name}").splitlines()
    if not 1 <= start <= end <= len(lines) or end - start >= 12:
        raise ValueError("原件范围无效")
    excerpt = "\n".join(lines[start - 1:end])
    if not excerpt.strip() or len(excerpt) > 1500:
        raise ValueError("原件为空或过长")
    if not plain(path) or path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("原件应是当前项目内的常规文件")
    current = path.read_text(encoding="utf-8")
    needle = "\n" + excerpt + "\n"
    haystack = "\n" + current + "\n"
    if needle not in haystack or haystack.find(needle) != haystack.rfind(needle):
        raise ValueError("原文已变或定位不唯一，回查现行依据")
    return excerpt


def topic(source: str, cue: str, key: str) -> set[str]:
    words = {w.strip().casefold() for w in re.split(r"[,、，;；/]", cue) if len(w.strip()) >= 2}
    if key:
        words.update(s.casefold() for s in (key, Path(source).stem) if len(s) >= 3)
    return words


def revisions(ref: str, cue: str, key: str = "") -> tuple[str, ...]:
    """定位原件以外的同主题修订和历史撤回。"""
    sha, source, _ = active_reference(ref).split(":")
    return later(sha, source, topic(source, cue, key))


def change_locations(entries: dict, pending: dict[str, list[str]]) -> None:
    """只提示待复核主题的历史位置，不改变核验结果。"""
    selected = dict.fromkeys(k for keys in pending.values() for k in keys)
    locations = {}
    for key in list(selected)[:3]:
        cue, _, ref = entries[key]
        try:
            sha, source, _ = active_reference(ref).split(":")
            words = topic(source, cue, key)
            terms = sorted(w for w in words if re.fullmatch(r"[\w -]{2,64}", w))
            if not terms:
                continue
            rows = git("log", "-4", "--format=%h", "--abbrev=12", "--no-show-signature",
                       "--full-history", "--diff-merges=first-parent", "--no-renames",
                       "--no-ext-diff", "--no-textconv", "--no-patch", "-i", "-G", "|".join(terms),
                       sha + "..HEAD", "--", *DOCS, timeout=2)
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
        commits = tuple(r for r in rows.splitlines() if re.fullmatch("[0-9a-f]{12,64}", r))
        if commits:
            locations.setdefault(commits, []).append(key)
    if locations:
        print("主题变动线索（可能包含删文，核对提交和父版本，不能据此确认权限）")
        for commits, keys in locations.items():
            print("、".join(keys), *commits)


def line_origins(ref: str) -> set[str]:
    """引用片段中含文字的行各自最后一次修改所在的提交。"""
    sha, name, span = active_reference(ref).split(":")
    start, end = map(int, span.split("-"))
    data = git("--literal-pathspecs", "-c", "blame.ignoreRevsFile=", "blame", "--no-textconv", "--line-porcelain",
               "-L", f"{start},{end}", sha, "--", name, timeout=2)
    origins = set()
    expected = start
    current = None
    for line in data.split("\n"):
        if current is None:
            if not line:
                continue
            match = re.fullmatch(r"([0-9a-f]{40}(?:[0-9a-f]{24})?) \d+ (\d+)(?: \d+)?", line)
            if not match or int(match[2]) != expected:
                raise ValueError("行位置不符")
            current = match[1]
        elif line.startswith("\t"):
            if any(char.isalnum() for char in line):
                origins.add(current)
            current = None
            expected += 1
    if current or expected != end + 1 or not origins:
        raise ValueError("无法定位完整片段")
    return origins


def provenance(refs: dict[str, str], *, recovery: bool = False) -> list[str]:
    """行来源只用作历史入口，不能判定批准或撤销。"""
    by_commit: dict[str, list[str]] = {}
    unknown = []
    try:
        shallow = git("rev-parse", "--is-shallow-repository", timeout=2).strip() != "false"
    except (OSError, ValueError, subprocess.SubprocessError):
        shallow = True
    for key, ref in refs.items():
        if shallow:
            unknown.append(key)
            continue
        try:
            for sha in sorted(line_origins(ref)):
                by_commit.setdefault(sha, []).append(key)
        except (OSError, ValueError, subprocess.SubprocessError):
            unknown.append(key)
    groups = sorted(by_commit.items(), key=lambda pair: -len(pair[1]))
    result = []
    for sha, keys in groups[:4]:
        label = "同一提交改写" if len(keys) > 1 else "引用行最后修改"
        result.append(f"{label} · {'、'.join(keys)} · git show --stat {sha[:12]}")
    if len(groups) > 4:
        result.append(f"另有 {len(groups) - 4} 个来源提交未展示。")
    if unknown:
        result.append(f"来源未核实 · {'、'.join(unknown)}。历史不完整或无法定位，不得视为独立佐证。")
    if any(len(keys) > 1 for _, keys in groups):
        if recovery:
            result.append("同批入库的材料不能相互佐证同一主张。同一提交也不否定各自独立的决定。")
        else:
            result.append("同一提交里的多份材料不能相互证明。请核对这次修改、此前版本和独立决策依据，不要仅凭同源回退。")
    elif groups:
        result.append("引用行的最后修改仅供追溯，提交号不同也不能证明依据独立。")
    return result


def display_path(name: str) -> str:
    return "".join(c if c.isprintable() else "?" for c in name)[:180]


def index_hint(root: Path) -> str:
    """只提示索引规模。"""
    path = root / LEGACY if existing(root / LEGACY) else root / INDEX
    if not plain(path):
        return ""
    body = read_index(path)
    if body.splitlines()[:1] != ["# Project Memory"]:
        return ""
    try:
        count = len(index(body))
    except ValueError:
        return "Project Memory 索引异常。涉及历史决策时先核查原件，勿覆盖索引。"
    action = "先看标题，按需回查。" if count else "空索引，无需检索。"
    return (f"当前仓库已启用 project-memory（{count} 条）。仅处理本仓库的开发或接手时使用该技能。"
            f"{action}交付前判断是否有可复用变更，按技能回执。只读、隔离评测跳过。")


def history(key: str) -> None:
    """列出近期同键索引位置，不恢复旧决定。"""
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", key):
        raise ValueError("历史键名无效")
    name = "PROJECT_MEMORY.md"
    commits = git("log", "-12", "--format=%H", "--no-show-signature", "--first-parent",
                  "--diff-merges=first-parent", "--no-textconv", "--no-ext-diff",
                  "-G", f"^- {key} [|]", "--", name)
    previous = None
    results = []
    for revision in commits.splitlines():
        if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", revision):
            continue
        spec = f"{revision}:{name}"
        try:
            if int(git("cat-file", "-s", spec)) > 4803:
                continue
            record = index(git("cat-file", "blob", spec).removeprefix("\ufeff")
                           .replace("\r\n", "\n")).get(key)
        except (ValueError, subprocess.CalledProcessError):
            continue
        if record is not None and record != previous:
            results.append(spec)
        previous = record
        if len(results) == 3:
            break
    if not results:
        raise ValueError("近期可读索引未找到该键，不能据此判定撤销")
    print(f"{key} 历史线索，非现行授权。核查后续变更后再决定是否恢复。")
    print("\n".join(results))


def snapshot(ref: str, cue: str, key: str) -> tuple[str, tuple[str, ...]]:
    """原件及后续变动。"""
    excerpt = evidence(ref)
    return excerpt, revisions(ref, cue, key)


def recover(entries: dict[str, tuple[str, str, str]], selected: list[str]) -> None:
    """独立事项逐项复核，缺证不返回摘要或旧原文。"""
    valid: dict[str, str] = {}
    output = []
    pending: dict[str, list[str]] = {}
    for key in selected:
        if key not in entries:
            output.append(f"{key} · 暂停，索引未命中")
            continue
        cue, _, ref = entries[key]
        try:
            excerpt, changes = snapshot(ref, cue, key)
        except ExpiredReference:
            output.append(f"{key} · 暂停，期限已过，不自动续期")
        except (ValueError, OSError, subprocess.SubprocessError):
            output.append(f"{key} · 暂停，原件或版本无法核实")
        else:
            if changes:
                for name in changes[:6]:
                    pending.setdefault(display_path(name), []).append(key)
                if len(changes) > 6:
                    pending.setdefault("还有其他变动", []).append(key)
                output.append(f"{key} · 暂停，存在变动，待复核")
            else:
                valid[key] = ref
                output.append(f"{key} · 原文匹配\n{ref}\n{excerpt}")
    print("按每份原件分别判断当前事项。原文匹配本身不授予权限，须核对决定人、范围、期限及后续变更。缺证项和依赖它的决定暂停，不用转述补全。其他独立事项仍按各自有效的决定处理。")
    change_locations(entries, pending)
    for name, keys in pending.items():
        print("共同复核", name, "·", "、".join(keys))
    if valid:
        print("\n".join(provenance(valid, recovery=True)))
    print("\n".join(output))
    if len(valid) != len(selected):
        sys.exit(1)


def events(folder: str, ids: list[str]) -> None:
    """按业务编号定位当前分支的执行记录，不判定执行结果。"""
    scope = folder.removesuffix("/")
    if not re.fullmatch(r"[\w ./-]+", scope) or any(
        not part.strip() or part.startswith(".") for part in scope.split("/")
    ):
        raise ValueError("请指定项目内的记录目录")
    ids = list(dict.fromkeys(ids))
    if not 1 <= len(ids) <= 12 or any(not re.fullmatch(r"[\w][\w.-]{0,47}", x) for x in ids):
        raise ValueError("请给出 1 至 12 个业务编号")
    pattern = re.compile(r"(?<![\w.-])(?:" + "|".join(map(re.escape, ids)) + r")(?![\w.-])")
    hits: dict[str, list[str]] = {x: [] for x in ids}
    paths = [":(top,glob,icase)" + scope + "/**/*" + ext
             for ext in (".md", ".rst", ".txt", ".tsv", ".csv")]
    group = "|".join(x.replace(".", "[.]") for x in ids)
    matcher = f"(^|[^[:alnum:]_.-])({group})([^[:alnum:]_.-]|$)"
    raw = git("log", "-65", "--first-parent", "--diff-merges=first-parent",
              "--no-show-signature", "--format=%H", "--diff-filter=AM",
              *DELTA, "-G", matcher, "HEAD", "--", *paths)
    fields = iter(raw.rstrip("\0").split("\0") if raw else [])
    candidates = []
    sha = ""
    incomplete = False
    for token in fields:
        if re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", token):
            sha = token
            continue
        name = next(fields, "")
        if not sha or not name:
            raise ValueError("无法核对历史候选")
        _, mode, _, blob, _ = token.split()
        if (mode not in ("100644", "100755") or not name.startswith(scope + "/")
                or not re.fullmatch(r"[\w ./-]+", name)
                or any(p.startswith(".") for p in name.split("/"))
                or Path(name).name.casefold() == LEGACY.name.casefold()):
            continue
        if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", blob):
            raise ValueError("无法核实记录版本")
        if len(candidates) == 64:
            incomplete = True
            break
        candidates.append((sha, name, blob))
    blobs = archived(list(dict.fromkeys(row[2] for row in candidates)), READ_LIMIT)
    limit = min(8, 48 // len(ids))
    seen = set()
    for sha, name, blob in candidates:
        data = blobs.get(blob)
        if data is None or b"\0" in data:
            incomplete = True
            continue
        try:
            lines = data.decode("utf-8-sig").splitlines()
        except UnicodeError:
            incomplete = True
            continue
        for number, line in enumerate(lines, 1):
            for key in dict.fromkeys(pattern.findall(line)):
                stamp = (key, name, number, line)
                if stamp in seen:
                    continue
                if len(hits[key]) >= limit:
                    incomplete = True
                    continue
                seen.add(stamp)
                hits[key].append(f"{sha}:{name}:{number}")
    print("仅列已提交的候选位置，不代表已核验或获授权。须打开原件，核对行为、对象、版本、时间和更正。")
    print("执行须有执行依据，未执行须有覆盖指定范围的明确记录。找不到、仅获批或一次失败均不能据此定案。")
    print(f"仅查首父历史中编号涉及的变动。未提交、浅历史或截断可能漏项，每个编号最多列 {limit} 行。")
    if incomplete:
        print("有未展示或无法核对的候选。请按编号缩小范围并核查原件。")
    for key, locations in hits.items():
        print(key, *locations or ["本次未定位，保留未知"], sep="\n  ")
    if incomplete or not all(hits.values()):
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("keys", nargs="*")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--events", metavar="DIR", help="按业务编号在指定目录的 Git 历史中定位记录")
    mode.add_argument("--history", metavar="KEY", help="查近期历史索引位置")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--recover", action="store_true", help="逐项找回独立原件，缺证时保留其余项并返回失败")
    mode.add_argument("--action", action="store_true", help="仅查看指定键的原件，不显示索引摘要")
    parser.add_argument("--require-source", action="append", default=[], metavar="KEY",
                        help="检查或收尾时要求该键仅存原件定位，可重复")
    mode.add_argument("--init", action="store_true")
    mode.add_argument("--finish", choices=["updated", "unchanged", "skip"])
    args = parser.parse_args()
    if args.recover and (not args.keys or len(set(args.keys)) > 8
                         or any(not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", k) for k in args.keys)):
        parser.error("恢复时请指定 1 至 8 个有效键名")
    if args.require_source and not (args.check or args.finish in ("updated", "unchanged")):
        parser.error("原件模式约束仅适用于检查或核实回执")
    cwd = Path.cwd()
    root = project_root()
    if not cwd.is_relative_to(root) or not (root / ".git").exists():
        raise ValueError("无法确认当前 Git 工作区")
    if cwd != root:
        if args.init:
            raise ValueError("仅允许在项目根目录初始化")
        os.chdir(root)
    if args.keys and (args.init or args.check or args.finish in ("skip", "updated") or args.history is not None):
        parser.error("选项不能与位置参数混用")
    if args.events is not None:
        events(args.events, args.keys)
        return
    if args.history is not None:
        history(args.history)
        return
    path = index_path()
    if path.is_symlink():
        raise ValueError("索引不能是符号链接")
    if not path.exists():
        raise ValueError("尚无长期索引。可通过 handoff.py resume 查看任务，或用 onboard.py assess 评估")
    body = read_index(path)
    entries = index(body)
    if args.init:
        print("索引已存在，保留原内容")
        return
    if args.finish == "skip":
        print(f"project-memory finish={args.finish}（智能体声明）")
        return
    if args.finish in ("updated", "unchanged"):
        if not entries:
            raise ValueError("空索引没有可核查的记录，移空请用 --check，无需记录请用 --finish skip")
        args.check = True
    if not args.check and not args.keys:
        if args.action:
            print("仅列键名，尚未核查原件", *entries)
            return
        for key, (cue, claim, ref) in entries.items():
            try:
                active_reference(ref)
            except ValueError as error:
                print(key, "暂停引用", error)
            else:
                print(key, "原件定位" if claim == "@source" else cue)
        return
    output: list[str] = []
    pending: dict[str, list[str]] = {}
    selected = list(dict.fromkeys(args.keys)) if args.keys else list(entries)
    if args.recover:
        recover(entries, selected)
        return
    require_sources(entries, args.require_source)
    if not set(args.require_source).issubset(selected):
        raise ValueError("原件键不在核查范围内")
    for key in selected:
        if key not in entries:
            raise ValueError("未命中，回查原件")
        cue, claim, ref = entries[key]
        try:
            excerpt, changes = snapshot(ref, cue, key if args.action or claim == "@source" else "")
            for name in changes[:6]:
                pending.setdefault(display_path(name), []).append(key)
            if len(changes) > 6:
                pending.setdefault(f"另有 {len(changes) - 6} 个变动路径", []).append(key)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            raise ValueError(f"{key} 原件待核实 {ref} {error}") from error
        if not args.check:
            source_only = args.action or claim == "@source"
            if changes:
                title = key if source_only else f"{key} {cue}"
                output.append(f"{title} · 仅历史定位 {ref}，暂停沿用。"
                              "查后续决定，分别核对修订、撤销、保留与期限。材料不可达时保留未知。")
            elif source_only:
                output.append(f"{key} · 仅原件，需核实当前授权\n{ref}\n{excerpt}")
            else:
                output.append(f"{key} {cue} · {claim}\n{ref}\n{excerpt}")
    if pending:
        details = "、".join(f"{name}（{','.join(keys)}）" for name, keys in pending.items())
        print(f"待复核：{details} 相对引用版本有变化。原文匹配不代表规则仍有效，采用前核查适用范围。")
    if args.action and pending:
        change_locations(entries, pending)
    if (args.finish or args.action or args.require_source) and pending:
        raise ValueError("仍有待复核项，不确认沿用。核实后引用当前版本。")
    if args.action:
        output[:0] = provenance({key: entries[key][2] for key in selected})
    if args.finish:
        print(f"project-memory finish={args.finish}（智能体声明）")
    print(f"原文匹配 {len(selected)}/{len(entries)} 条，索引 {len(body)}/1200 字符"
          if args.check else "\n".join(output))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"暂停引用 · {exc}")
