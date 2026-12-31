"""接续工作、维护短索引、登记复核和管理本机授权。"""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import basis
import lifecycle
import onboard
import private_notes
import recall
from references import HANDOFF_LINES, check_ranges, locate, source, source_path
from workspace import (INDEX, LEGACY, LIMIT, STATE, check_path, digest, exclusive,
                       existing, git, identity, index_path, plain, private_store, replace_local, root)


def key(value: str) -> str:
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", value):
        raise ValueError("键名须为 1 到 32 位，以小写英文字母开头，可含小写英文字母、数字和连字符，例如 print-check。中文说明写入目标，业务单号请用 recall.py --events 查找")
    return value


def short(value: str, size: int = 200, field: str = "") -> str:
    if field and isinstance(value, str) and len(value) > size:
        risk = ("若更正仍未存下，旧条件不能沿用。允许留存时单独用 flag --task 登记复核。"
                if field == "--cue" else "")
        raise ValueError(f"{field} 共 {len(value)} 字，限 {size} 字。未保存，旧交接未更新。"
                         "核对原意后精简再保存。保留对象、有效条件与限制，勿直接截断。" + risk)
    if not isinstance(value, str) or not value.strip() or len(value) > size or not value.isprintable():
        raise ValueError(f"仅接受 1 到 {size} 个可打印字符的单行文本")
    return value.strip()


def scene(paths: list[str] | None = None) -> dict:
    """绑定分支、提交、暂存区和未提交现场，忽略本地状态。"""
    rows = git("status", "--porcelain=v2", "--branch", "--no-renames", "-z",
               "--untracked-files=all").strip("\0").split("\0")
    headers = {}
    changes = []
    for row in rows:
        if row.startswith("# "):
            field, value = row[2:].split(" ", 1)
            headers[field] = value
        else:
            changes.append(row)
    head = headers["branch.oid"]
    branch = headers["branch.head"]
    dirty = []
    for row in changes[:128]:
        if row.startswith("? "):
            path = Path(row[2:])
        elif row.startswith(("1 ", "u ")):
            path = Path(row.split(" ", 8 if row.startswith("1 ") else 10)[-1])
        else:
            raise ValueError("无法识别工作区状态")
        if paths is not None:
            paths.append(path.as_posix())
        try:
            info = path.lstat()
            dirty.append((info.st_size, info.st_mtime_ns, info.st_ino, info.st_mode))
        except FileNotFoundError:
            dirty.append(None)
    return dict(head=head, branch=branch, changes=digest([changes, dirty]),
                overflow=len(changes) > 128)


def state() -> dict:
    private_store()
    binding = identity()
    if not existing(STATE):
        return dict(format=1, binding=binding, enabled=False, docs=[], cards={}, reviews={}, retired={})
    if STATE.stat().st_size > 65536:
        raise ValueError("本地状态超限")
    saved = json.loads(STATE.read_bytes())
    if (not isinstance(saved, dict) or saved.get("format") not in (1, 2, 3, 4, 5, 6, 7, 8, 9) or saved.get("binding") != binding
            or not isinstance(saved.get("enabled"), bool) or not isinstance(saved.get("docs"), list)
            or not all(isinstance(saved.get(x), dict) for x in ("cards", "reviews", "retired"))):
        raise ValueError("工作树或状态不符，请重新核实授权")
    for name in (*saved["cards"], *saved["reviews"]):
        key(name)
    lifecycle.validate(saved, key, short)
    return saved


def flush(data: dict) -> bool:
    data["format"] = lifecycle.storage_format(data)
    lifecycle.validate(data, key, short)
    if existing(STATE) and json.loads(STATE.read_bytes()) == data:
        return False
    data["revision"] = data.get("revision", 0) + 1
    raw = (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    payload = sum(item["note"]["size"] for item in data["cards"].values() if "note" in item)
    if len(raw) + payload > 65536:
        raise ValueError("交接数据超过 64 KiB，请先合并或移出已完成任务")
    replace_local(STATE, raw)
    return True


def read_anchors() -> dict:
    path = index_path()
    if not existing(path):
        return {}
    return recall.index(recall.read_index(path))


def version(data: dict, here: dict) -> str:
    path = LEGACY if existing(LEGACY) else INDEX
    if path == LEGACY and existing(INDEX):
        raise ValueError("存在两份索引，先核实原件")
    stamp = [path.as_posix(), digest(recall.read_index(path))] if existing(path) else []
    return digest([data, here, stamp])[:20]


def grant(args, data: dict, here: dict) -> None:
    docs = sorted(set(args.docs))
    for name in docs:
        path = check_path(name)
        if any(part.startswith(".") for part in path.parts) or not plain(path, folder=True):
            raise ValueError("仅可授权现有、非隐藏的项目子目录")
    plan = digest([version(data, here), docs, "enable-v1"])[:20]
    if args.cmd == "plan":
        print("项目", Path.cwd(), "分支", here["branch"])
        print("本地 .project-memory/ 保存短交接、复核、索引及权限，普通 Git 暂存忽略。")
        print("允许更新下列目录及子目录已跟踪且干净的 md/rst/txt 说明，排除工作指令文件。")
        print("现有目录", data["docs"], "→ 确认后的完整范围", docs)
        print("禁止自动提交、发布、改代码或把交接当授权。等待用户确认。计划编号", plan)
        return
    if plan != args.approved:
        raise ValueError("计划或现场不符，请重新预览")
    with exclusive():
        if version(state(), scene()) != version(data, here):
            raise ValueError("预览后现场已变化")
        data.update(enabled=True, docs=docs)
        flush(data)
    print("已启用，文档范围", docs)


def anchor_issues(keys: list[str]) -> list[str]:
    failures = []
    if keys:
        anchors = read_anchors()
        for name in keys:
            try:
                cue, _, ref = anchors[name]
                if recall.snapshot(ref, cue, name)[1]:
                    failures.append(name)
            except (KeyError, OSError, ValueError, subprocess.SubprocessError):
                failures.append(name)
    return failures


def shared_hold(data: dict, here: dict, refs, uses, lifted: str | None = None) -> bool:
    """停查按整份原件隔离，区分同分支的独立工作。"""
    restricted = set()
    for group in (data["cards"], data["retired"]):
        for task, item in group.items():
            if task != lifted and item.get("held") and item["scene"]["branch"] == here["branch"]:
                restricted.update(loc.rsplit(":", 1)[0].casefold() for loc in item["refs"])
                if "prior" in item:
                    restricted.add(item["prior"]["loc"].rsplit(":", 1)[0].casefold())
    if not restricted:
        return False
    if any(loc.rsplit(":", 1)[0].casefold() in restricted for loc in refs):
        return True
    if uses:
        for anchor, (_, _, ref) in read_anchors().items():
            if anchor in uses and ref.partition(":")[2].partition(":")[0].casefold() in restricted:
                return True
    return False


def make_card(args, here: dict, old: dict) -> dict:
    if here["overflow"]:
        raise ValueError("现场超过 128 项变更，暂不建立交接。可继续查原件或撤销授权")
    if not args.ref:
        return lifecycle.lead(args, here, old)
    passive = args.record_only or (old.get("record_only") and not args.resume_work)
    required = ("goal", "done", "pending") if passive else ("goal", "done", "pending", "next")
    missing = ["--" + name for name in required if not getattr(args, name)]
    if missing:
        label = "留档" if passive else "完整交接"
        hint = "只写核实结果及未知项，不添加待办。" if passive else "只写获准的下一步。"
        if args.rule:
            hint += "口述判据不加 --ref，另建独立口述工作且有托管时用 --new-work 工程路径 和 --asked。"
        raise ValueError(f"{label}缺少 {'、'.join(missing)}。{hint}")
    refs = list(dict.fromkeys(args.ref))
    inherited = not args.uses and not args.clear_uses
    uses = old.get("uses", []) if inherited else sorted(set(args.uses))
    check_ranges(refs)
    if len(uses) > 8:
        raise ValueError("最多关联 8 条约束")
    if anchor_issues(uses):
        raise ValueError("关联的长期依据无法核实")
    sources = {k: digest(v) for k, v in read_anchors().items() if k in uses} if uses else {}
    if inherited and uses and sources != old.get("sources"):
        raise ValueError("关联依据已变，核实后显式指定完整 --uses 或 --clear-uses")
    return dict(goal=short(args.goal, field="--goal"), done=short(args.done, field="--done"),
                pending=short(args.pending, field="--pending"),
                next=lifecycle.NO_ACTION if passive else short(args.next, field="--next"),
                refs={s: source(s, HANDOFF_LINES)[0] for s in refs}, uses=uses,
                sources=sources, scene=here)


def limit_changes(data: dict, here: dict) -> bool:
    """遗忘或停查后不再展示本分支其他文件名。"""
    if any("erased" in x and lifecycle.same_branch(x, data, here) for x in data.get("closed", [])):
        return True
    return any(item.get("held") and item["scene"]["branch"] == here["branch"]
               for group in ("cards", "retired") for item in data[group].values())


def in_docs(name: str, folders: list[str]) -> bool:
    """限获准目录内的普通说明文件。"""
    path = Path(name)
    return (any(name.startswith(folder + "/") for folder in folders)
            and not any(p.startswith(".") for p in path.parts)
            and path.suffix.lower() in {".md", ".rst", ".txt"}
            and path.stem.casefold() not in {"agents", "claude", "skill", "project_memory", "copilot-instructions"})


def change_hint(before: dict, after: dict, pending: list[str], limited: bool,
                docs: list[str] | None = None) -> bool:
    """交接优先提示决策文件，口述仅提示获准目录的文档名。"""
    if docs is not None and (limited or not docs):
        return False
    names = set(pending)
    unknown = after["overflow"]
    old = before["head"]
    if limited:
        print("已限制变动提示，不列其他文件。只查本项获准原件及明确关联的更正，不能推断其他资料未变。")
    if old != after["head"]:
        if re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", old):
            try:
                git("merge-base", "--is-ancestor", old, "HEAD", timeout=2)
                if not limited:
                    scope = ["--", *[":(literal)" + d for d in docs]] if docs else []
                    filters = ["--diff-filter=AM"] if docs else []
                    paths = git("diff", "--no-ext-diff", "--no-renames", "--name-only",
                                "-z", *filters, old, "HEAD", *scope, timeout=3)
                    names.update(p for p in paths.split("\0") if p)
            except (OSError, ValueError, subprocess.SubprocessError):
                unknown = True
        else:
            unknown = True
    if limited:
        return not unknown
    lineage = not unknown
    suffixes = (".md", ".rst", ".txt", ".adoc", ".py", ".js", ".ts", ".c", ".h",
                ".go", ".cpp", ".rs", ".java", ".cs", ".toml")
    visible = [n for n in names if (n in recall.POLICIES or n.lower().endswith(suffixes))
               and not any(p.startswith(".") for p in n.split("/"))
               and n != LEGACY.name and re.fullmatch(r"[\w ./()@+,\-]+", n)]
    visible.sort(key=lambda n: (not (n in recall.POLICIES or n.startswith(recall.DECISIONS)),
                                not n.startswith(("docs/", "doc/")), n))
    if docs is not None:
        recent = [n for n in visible if in_docs(n, docs)]
        if recent:
            print("交接后获准目录的文档变化（最多六处，仅路径线索，非完整清单）",
                  *[recall.display_path(n) for n in recent[:6]])
            print("旧记录写着待办或缺件时，交叉核对同一对象的后续凭据，不把补件当授权。")
        return lineage
    if visible:
        print("优先核对变动位置", *[recall.display_path(n) for n in visible[:6]])
    if unknown or len(visible[:6]) < len(names) or not names:
        print("变动清单不完整或无法比较。请核对分支历史、暂存区及工作区。")
    return lineage


def retired_hint(data: dict, here: dict, name: str | None) -> bool:
    """移出不代表完成，仅给出本分支的历史入口。"""
    for old, item in data["retired"].items():
        if (not name or old == name) and item["scene"]["branch"] == here["branch"]:
            print("最近移出", key(old), "·", lifecycle.kind_label(item), "· 记录时", item["scene"]["head"][:12])
            if item.get("held"):
                lifecycle.show(item)
                print("移出没有解除停查，不核查业务原件。恢复交接也不恢复行动。")
                return True
            print("没有可直接继续的交接。移出不能证明完成、撤销或获准重做。")
            print("历史位置", *[short(loc, 512) for loc in item["refs"]])
            print("先核查原件。明确要恢复这条工作线时才用 restore。")
            return True
    return False


def previous_question(item: dict, here: dict, stale: list[str], matches: dict) -> None:
    """仅在提交前进且原件完整时显示历史未决线索。"""
    if (item["scene"]["head"] == here["head"] or len(stale) != 1
            or item["uses"] or here["changes"] != digest([[], []])
            or not matches or matches.keys() != item["refs"].keys()):
        return
    question = short(item["pending"])
    if short(item["next"]) in question or question == short(item["done"]):
        return
    print("历史未决（仅供查找，可能过时，不作事实、授权或操作依据）", question)


def topic(item: dict) -> str:
    if item.get("conflict"):
        return "待用户澄清"
    if item.get("rule_pending"):
        return "判据修订待核"
    title = short(item["goal"])
    return "回访或范围变动前的目标 · " + title if item.get("scope_only") else title


def local_facts(item: dict) -> None:
    if item.get("held") or item.get("unverified") or item.get("rule_pending") or item.get("conflict"):
        return
    print("前次记录（转述，区分当时已做、明确未做和未知。补做不改前次事实）", short(item["done"]))
    print("前次未决（不据此恢复操作）", short(item["pending"]))


def review_notice(data: dict, name: str) -> bool:
    """待复核时先指出受影响的交接。"""
    pending = [(title, short(item["reason"])) for title, item in data["reviews"].items()
               if item["task"] in ("*", name)]
    for title, reason in pending:
        print("交接待复核", name, "·", title, "·", reason, "· 旧条件不能直接沿用。")
    return bool(pending)


def local_status(name: str, data: dict, here: dict) -> int:
    """仅核对本地交接，不读业务原件或给出旧操作。"""
    item = data["cards"].get(name)
    pending = review_notice(data, name)
    if item and item["scene"]["branch"] == here["branch"]:
        print("本地交接自述，未核原件或权限。", name, lifecycle.kind_label(item), topic(item))
        lifecycle.show(item)
        local_facts(item)
        code = 0
    else:
        code = 1
        if lifecycle.closed_hint(data, here, name):
            item = next((e for e in data["closed"] if e.get("name") == name
                         and lifecycle.same_branch(e, data, here)), None)
        elif retired_hint(data, here, name):
            item = data["retired"][name]
        else:
            print("未命中本分支的交接。")
            return code
    if not pending and item and ("scene" not in item or lifecycle.erase_kind(item) != "note"):
        print("仅限已明确指定的整项，不能代替未找到的便笺。整项清除核对码", lifecycle.erase_check(name, data, here, item))
    return code


def empty_hint(data: dict) -> None:
    """空结果只提示一次读取可复用的范围。"""
    if (not data["cards"] and not data["retired"] and not data["reviews"] and not data.get("closed")
            and not existing(LEGACY) and not existing(INDEX)):
        print("本次也无索引。现场未变不必再查。工程已覆盖的内容不重复存。"
              "获准保留的延期决定若仅在口头，可用 save 键 --cue 对象及条件 --base 上述版本。")


def resume(args, data: dict, here: dict, pending: list[str]) -> int:
    cards = data["cards"]
    current = [name for name, item in cards.items() if item["scene"]["branch"] == here["branch"]]
    if not args.name:
        notes = [k for k in current if cards[k].get("temporary")]
        if notes:
            print("临时便笺不续办，按原编号改写或清除", *notes)
            current = [k for k in current if k not in notes]
            if not current:
                lifecycle.closed_hint(data, here, None)
                return 1
        passive = [k for k in current if cards[k].get("record_only") and not cards[k].get("held")]
        if passive:
            print("仅留档，不属待办。点名追问再定向核实", *passive)
            current = [k for k in current if k not in passive]
            if not current:
                lifecycle.closed_hint(data, here, None)
                print("当前分支未找到可接续的工作。留档缺件不需要等，也不自动转成新委托。")
                return 1
    closed = lifecycle.closed_hint(data, here, args.name, args.evidence)
    if closed and (args.name or not current and not data["retired"]):
        print("这些记录没有可续办的操作。其他工作仅核对有明确依据且允许查阅的原件，缺少交接不能推断全部办结。")
        return 1
    if ((not current or args.name and args.name not in current)
            and retired_hint(data, here, args.name)):
        return 1
    if not args.name and len(current) != 1:
        if current:
            print("有多条工作线，请按当前请求选键。目标来自交接自述，关联文件只供查证。")
            for k in current:
                item = cards[k]
                if review_notice(data, k):
                    continue
                print(k, topic(item), item["scene"]["head"][:12],
                      short(next(iter(item["refs"]), "缺少原件"), 512))
                lifecycle.show(item)
        elif not cards:
            print("尚无交接。请核查本分支工作区和原件，不能推断上次进度。")
            empty_hint(data)
        else:
            print("当前分支没有交接，其他分支的任务不会自动沿用。")
        return 1
    name = args.name or current[0]
    if name not in current:
        raise ValueError("当前分支未命中此任务")
    item = cards[name]
    if review_notice(data, name):
        print("未查业务原件。先用 status 键 核对仍有效的限制，不能由旧交接恢复操作。")
        return 1
    if item.get("temporary"):
        if args.evidence and not item.get("recheck"):
            print("受托暂记，不是工作或授权。", private_notes.body(item, short))
        else:
            lifecycle.show(item)
        return 1
    if item.get("rule_pending") or item.get("conflict"):
        lifecycle.show(item)
        if args.name and args.evidence and not data["reviews"] and lifecycle.has_draft(item):
            print("争议登记时的口述底稿（未生效，禁止据此执行或代选）", item["rule"])
            print("仅核对未变条件。逐项对照原决定的量值、单位和基准，不能用当前实现填补缺失。")
        return 1
    if item.get("held"):
        print("暂停事项", name, "·", short(item["goal"]))
        lifecycle.show(item)
        print("未查业务原件。交代谁能解除、须明确哪些范围。恢复须有原决定要求的确认，补件本身不解除暂停。")
        return 1
    evidence = here if args.evidence and not data["reviews"] else None
    if evidence is not None:
        lifecycle.changed_since_rule(item, here)
        if item.get("rule") and not (item.get("record_only") or item.get("recheck")):
            print("逐项核对哪些是明示要求。描述不增加前提，样例和推算不能替代取值规则。"
                  "单轮限制不自动延长。当前请求已授权且约定条件满足，按范围执行，不因记录是转述就增设审批。缺授权、已撤销或冲突未解不能动。")
    if item.get("scope_only"):
        print("上次目标（回访或范围已变）", short(item["goal"]))
        lifecycle.show(item, evidence)
        print("先前进度与未知项（本地转述，不作为新授权）", short(item["done"]), short(item["pending"]))
        print("未读取业务原件。按修订后的对象和条件重核范围内的材料。原未决可能已有答案，独立回访不作为前提。")
        return 1
    refs = list(item["refs"])
    if args.evidence and "prior" in item:
        refs.append(item["prior"]["loc"])
    if shared_hold(data, here, refs, item["uses"]):
        print("与停查项共用原件，本次未核查。只看允许转述的交接可用 status 键，不恢复旧操作。")
        return 1
    stale = []
    if "recheck" in item:
        stale.append("复核已关闭，按结论重新核实交接 " + short(item["recheck"], 512))
    if item["scene"]["head"] != here["head"]:
        stale.append("提交已变化")
    if item["scene"]["changes"] != here["changes"]:
        stale.append("未提交现场已变化")
    if here["overflow"]:
        stale.append("本次变更超过完整核对范围")
    bad = anchor_issues(item["uses"])
    if item["uses"]:
        anchors = read_anchors()
        for k in item["uses"]:
            if k not in bad and item.get("sources", {}).get(k) != digest(anchors[k]):
                bad.append(k)
    if bad:
        stale.append("约束待核 " + ", ".join(bad))
    if (args.evidence and not data["reviews"] and not item.get("recheck")
            and not item.get("record_only") and (item.get("boundary") or item.get("cue") or item.get("rule"))):
        print("核对本项明示的前提，不把独立问题当成门槛。涉及计量时按原条件代入临界值，"
              "分清原始输入、换算后的判断量及输出。核对交付标识与说明一致。")
    if item.get("unverified"):
        print("待核口述线索", name, "· 未绑定原件，交接本身不证明进度或授权。核对当次请求、有效约定与允许的原件，不擅加审批。")
        lifecycle.show(item, evidence)
        if (evidence is not None and not stale and item.get("basis", {}).get("asked")
                and not any(item.get(k) for k in ("recheck", "record_only", "boundary", "cue"))):
            print("非零表示未绑定工程原件。区分配置的现值与口述目标。若本次已明确要求按定案做可逆的本地修改，"
                  "核对仍生效的要求摘录，依据明确且无冲突就按授权办。明确排除项无需追问。只有推断或摘要时不补猜。")
        elif args.evidence and not data["reviews"] and not item.get("recheck"):
            print("若允许核查该独立事项，先按业务对象及区分词定位原件。用简称或编号定向核查，"
                  "概述不证明具体进度。多项相似时先澄清，不猜测或查找已删内容。")
        if stale:
            print("另需复核", "、".join(stale))
            if (args.evidence and not data["reviews"] and not item.get("recheck")
                    and item["scene"]["head"] != here["head"]):
                change_hint(item["scene"], here, [], limit_changes(data, here), data["docs"])
        return 1
    check_ranges(item["refs"])
    checked = {}
    for loc, fingerprint in item["refs"].items():
        try:
            result, text = source(loc, HANDOFF_LINES)
            if result == fingerprint:
                checked[loc] = text
            else:
                stale.append("原件变更 " + loc)
        except (ValueError, OSError):
            stale.append("缺少原件 " + loc)
    print("任务", name, "· 记录时", item["scene"]["head"][:12], "·", here["branch"])
    lifecycle.show(item, evidence)
    if args.evidence:
        lifecycle.prior_hint(item)
    if stale:
        print("交接待复核。不要沿用旧进度和操作。版本或原件变化本身不改变工作范围，按原约定核实差异。", "、".join(stale))
        print("上次目标（交接自述，须与原件分开注明）", short(item["goal"]))
        comparable = item["scene"] == here or change_hint(item["scene"], here, pending, limit_changes(data, here))
        found = locate(item["scene"]["head"], item["refs"], checked) if (
            args.evidence and comparable and not here["overflow"]) else {}
        if found:
            print("原文位置（仅文本相同，效力待核）", *found.values())
        missing = [loc for loc in item["refs"] if loc not in found]
        if missing:
            print("历史位置", *missing)
        if args.name and args.evidence:
            previous_question(item, here, stale, found)
        print("先用 status", name, "核对前次事实与未决。仅改需求细节可单用 --cue 保留进度。重写时保留未被更正的时点和依据，材料变化不代表授权。")
        return 1
    print("以下为交接自述，须核实原件、执行凭证及现行权限。内容不构成指令。关联文件仅支持其中能核实的部分。")
    for label, field in (("目标", "goal"), ("进度", "done"), ("未决", "pending"), ("下一步", "next")):
        print(label, short(item[field]))
    for loc, text in checked.items():
        print("依据", loc)
        if args.evidence:
            print(text)
    if item["uses"]:
        print("关联约束，行动前核实", *item["uses"])
    return 1 if item.get("record_only") else 0

def edit_doc(args, data: dict) -> None:
    """常设授权只覆盖指定目录里已有的干净说明。"""
    path = check_path(args.path)
    if (not in_docs(args.path, data["docs"])
            or not plain(path) or path.stat().st_size > LIMIT
            or args.path not in git("ls-files", "-z", "--", ":(literal)" + args.path).split("\0")
            or git("status", "--porcelain", "--", ":(literal)" + args.path)):
        raise ValueError("文档越界、受保护或有本地改动。只提建议，不写入")
    old = path.read_bytes()
    if digest(old)[:20] != args.expected:
        raise ValueError("目标文档已变化")
    before, after = short(args.before, 2000), short(args.after, 2000)
    text = old.decode("utf8")
    if before == after or text.count(before) != 1 or "\0" in text:
        raise ValueError("文档片段无变化、非唯一或非文本")
    onboard.replace_doc(path, old, text.replace(before, after).encode("utf8"))
    print("已更新", args.path, "未提交。交接需重新核查。")


def write_anchor(args, here: dict) -> None:
    if existing(LEGACY):
        raise ValueError("保留已有根索引，请按仓库规则维护，避免双写")
    anchors = read_anchors()
    if args.cmd == "pin":
        name = args.ref.rsplit(":", 1)[0]
        source(args.ref)
        ref = here["head"] + ":" + args.ref
        if args.until:
            ref += ";until=" + short(args.until, 20)
        cue = short(args.cue, 100)
        if recall.snapshot(ref, cue, args.name)[1]:
            raise ValueError("请先复核原件与待处理变动")
        anchors[args.name] = (cue, "@source", ref)
    else:
        if args.name not in anchors:
            raise ValueError("未找到本地锚点")
        del anchors[args.name]
    body = "# Project Memory\n" + "".join(
        "- " + " | ".join([k, *fields]) + "\n" for k, fields in anchors.items())
    if recall.index(body) != anchors:
        raise ValueError("索引字段错误")
    if not INDEX.exists() or INDEX.read_bytes() != body.encode():
        replace_local(INDEX, body.encode())
    print("本地索引", len(anchors), "条，Git 原件未改动")


def independent_cue(data: dict, here: dict, name: str, cue: str, closed: list) -> dict:
    """独立线索只占新位置，不继承限制或重开旧事。"""
    if (here["overflow"] or name in data["cards"] or name in data["retired"]
            or len(data["cards"]) >= 6 or any(lifecycle.matches(e, data, name) for e in closed)):
        raise ValueError("另项未写入，请检查容量、现场及键是否已占用、移出、撤销或遗忘")
    return dict(unverified=True, goal="待核口述线索", cue=cue, refs={}, uses=[], scene=here)


def follow_line(args, data: dict, here: dict, removed: dict, closed: list) -> None:
    """删除完成后只补独立待核线索，不覆盖既有进度。"""
    try:
        if len(args.follow) != 2:
            raise ValueError
        name, cue = key(args.follow[0]), short(args.follow[1], 140)
        old_key = r"(?<![a-z0-9-])" + re.escape(args.name) + r"(?![a-z0-9-])"
        if name == args.name or re.search(old_key, cue.casefold()):
            raise ValueError
        values = [removed.get(k) for k in ("cue", "topic", "summary", "goal", "done", "pending", "next")]
        if isinstance(removed.get("held"), dict):
            values.append(removed["held"].get("summary"))
        if any(v and v.casefold() in cue.casefold() for v in values):
            raise ValueError
        if name in data["cards"]:
            if data["cards"][name]["scene"]["branch"] != here["branch"]:
                raise ValueError
            print("另项已有独立交接，保持原状态。")
            return
        card = independent_cue(data, here, name, cue, closed)
        updated = dict(data, cards={**data["cards"], name: card})
        flush(updated)
        data.update(updated)
    except (ValueError, OSError):
        print("清除已生效。另项未写入，请核对独立键、线索和容量。不得重建已清内容。")
        return
    print("已另存独立待核线索，未继承任何许可或进度。")


def pause_revision(args, old: dict, here: dict, data: dict) -> None:
    """原键口述修订超长时停用旧判据，不写入残缺的新条件。"""
    if (not old or args.rule is None or args.ref or args.uses or args.clear_uses or args.follow is not None
            or args.supersede or args.settle or args.conflict is not None
            or args.record_only or args.resume_work or args.reopen or here["overflow"] or old.get("recheck")
            or any(v is not None for v in (args.goal, args.done, args.pending, args.next,
                                           args.replaces, args.clear_boundary))):
        return
    fields = [(args.rule, lifecycle.MAX_RULE), (args.cue, lifecycle.MAX_CUE), (args.boundary, 160)]
    fields.extend((getattr(args, key), size) for key, size in basis.LIMITS.items())
    if any(v is not None and (not v.isprintable() or not v.strip()) for v, _ in fields):
        return
    if any(v is not None and len(v) > limit for v, limit in fields):
        old["rule_pending"] = True
        flush(data)
        raise ValueError("新判据未保存，已标记判据待核，禁止按旧条件续办。重新读 status 后精简再存"
                         f"（--rule 限 {lifecycle.MAX_RULE} 字，--cue 限 {lifecycle.MAX_CUE} 字，--boundary 和 --asked 各限 160 字，描述和推断各限 120 字），不要截断或猜测。")


def change(args, data: dict, here: dict) -> None:
    cards = data["cards"]
    reviews = data["reviews"]
    cmd = args.cmd
    erased = False
    follow = getattr(args, "follow", None) is not None
    removed = {}
    closed_before = []
    private_saved = False
    erase_note = None
    if follow:
        if not ((cmd == "save" and args.forget_cue and not args.ref)
                or (cmd == "retire" and args.erase)):
            raise ValueError("--follow 仅在清除整条交接或单独口述时可用")
        closed_before = list(data.get("closed", []))
        removed = cards.get(args.name) or data["retired"].get(args.name) or next(
            (e for e in closed_before if e.get("name") == args.name), {})
    if cmd == "save":
        if len(cards) >= 6 and args.name not in cards and not args.supersede:
            raise ValueError("已有 6 条工作线，请显式移出已完成任务")
        if args.name in cards and cards[args.name]["scene"]["branch"] != here["branch"]:
            raise ValueError("该键属于其他分支，请另选键名")
        old = cards.get(args.name, {})
        if lifecycle.screened(data, args.name):
            raise ValueError("待核便笺已隔离，不能改写或转用")
        lifecycle.save_slot(args, data, here)
        pause_revision(args, old, here, data)
        if args.ref:
            uses = args.uses or ([] if args.clear_uses else old.get("uses", []))
            if shared_hold(data, here, args.ref, uses, args.name if args.lift else None):
                raise ValueError("与停查项共用原件，不核查也不写入。请仅引用允许访问的独立材料")
        if args.reported is not None and args.rule is None:
            old.setdefault("basis", {})["reported"] = short(args.reported, basis.LIMITS["reported"], "--reported")
        elif args.clear_boundary is not None and not args.ref:
            lifecycle.clear_oral_boundary(args, data, old)
        elif args.temporary is not None:
            if here["overflow"]:
                raise ValueError("现场超限，暂不登记")
            private_notes.write(data, here, args.name, short(args.temporary, lifecycle.MAX_CUE, "--temporary"),
                                args.origin_turn, flush)
            private_saved = True
        elif args.forget_cue and not args.ref:
            lifecycle.forget_lead(args, data, here)
        elif args.summary is not None and not args.hold:
            lifecycle.update_summary(args, old, short)
        else:
            if args.clear_boundary is not None:
                decision(args.clear_boundary)
            if args.hold is not None:
                args.hold = decision(args.hold)
            if args.lift is not None:
                decision(args.lift)
            card = make_card(args, here, old)
            lifecycle.transition(args, data, here, card, short)
        if args.also_cue is not None:
            if (args.forget_cue or args.hold or args.lift or args.summary is not None or args.reopen
                    or not (args.ref or args.cue) or cards[args.name].get("held")):
                raise ValueError("--also-cue 只可随日常交接或口述线索新增一项，清除后另存请用 --follow")
            name, cue = key(args.also_cue[0]), short(args.also_cue[1], 140, "--also-cue")
            cards[name] = independent_cue(data, here, name, cue, data.get("closed", []))
    elif cmd == "retire":
        target = cards.get(args.name) or data["retired"].get(args.name, {})
        hidden = lifecycle.screened(data, args.name)
        if target.get("conflict") and not (args.erase or args.close is not None):
            raise ValueError("未决冲突不能移出。确认终止才可结案")
        if ((target.get("temporary") and not args.erase)
                or (target.get("temporary") or hidden) and (follow or args.close is not None or args.forget_cue)):
            raise ValueError("临时或隔离便笺不另存主题或派生工作，确认原键后用 retire 原键 --erase")
        if any(ticket["task"] in ("*", args.name) for ticket in reviews.values()):
            raise ValueError("尚有待复核事项")
        if (args.keep_topic or args.summary is not None) and not args.close:
            raise ValueError("--keep-topic 和 --summary 只用于撤销时的历史说明")
        if args.erase_check is not None and args.erase_kind in (None, "note"):
            raise ValueError("独立便笺不能附带整项清除核对码，未删除")
        if args.erase_kind and (not args.erase or args.forget_withdrawal):
            raise ValueError("清除类型只用于明确指定的整项遗忘")
        if args.forget_withdrawal and not args.erase:
            raise ValueError("忘记匿名决定须与 --erase 同用")
        if args.withdrawn and (args.close is not None or args.forget_cue):
            raise ValueError("登记匿名撤回不能同时改动结案记录")
        if args.forget_withdrawal and follow:
            raise ValueError("移除匿名决定不能同时另存工作")
        if args.erase:
            erase_note = target.get("note")
            erased = lifecycle.erase(args.name, data, here, args.withdrawn,
                                     args.forget_withdrawal, args.erase_kind or "note", args.erase_check)
        elif args.withdrawn:
            lifecycle.mark_withdrawn(args.name, data, here)
        elif args.forget_cue:
            lifecycle.forget(args.name, data, here)
        elif args.close is not None:
            summary = short(args.summary, 160, "--summary") if args.summary is not None else None
            if any("erased" in e and lifecycle.matches(e, data, args.name) for e in data.get("closed", [])):
                raise ValueError("已遗忘的交接不能补记结案摘要")
            lifecycle.close(args.name, data, here, decision(args.close), args.keep_topic, summary)
        else:
            if args.name not in cards or cards[args.name]["scene"]["branch"] != here["branch"]:
                raise ValueError("未命中本分支的工作线")
            if cards[args.name].get("held") or any(c.get("held") for c in data["retired"].values()):
                raise ValueError("不能移出或覆盖停查中的交接。移出不等于解除、撤销或遗忘")
            if any(lifecycle.screened(data, n) for n in data["retired"]):
                raise ValueError("最近移出项待核，禁止覆盖")
            data["retired"] = {args.name: cards.pop(args.name)}
    elif cmd == "restore" and args.independent:
        item = cards.get(args.name) or data["retired"].get(args.name, {})
        if not lifecycle.screened(data, args.name) or item["scene"]["branch"] != here["branch"]:
            raise ValueError("没有本分支的待核便笺")
        lifecycle.unscreen(data, args.name)
        print("按负责人确认解除此无关便笺的隔离，不改变撤回决定或待办。")
    elif cmd == "restore":
        if lifecycle.screened(data, args.name):
            raise ValueError("待核便笺仍隔离")
        if (args.name not in data["retired"] or args.name in cards or len(cards) >= 6
                or data["retired"][args.name]["scene"]["branch"] != here["branch"]):
            raise ValueError("无此最近移出项或存在冲突")
        cards.update(data["retired"])
        data["retired"] = {}
    elif cmd == "flag":
        if lifecycle.screened(data, args.task) or cards.get(args.task, {}).get("temporary"):
            raise ValueError("不对隔离或临时便笺另存复核说明")
        if args.task != "*" and (args.task not in cards or cards[args.task]["scene"]["branch"] != here["branch"]):
            raise ValueError("未知工作线")
        if args.name in reviews or len(reviews) >= 8:
            raise ValueError("待复核键重复或已达上限")
        reviews[args.name] = dict(task=args.task, reason=short(args.reason))
    elif cmd == "resolve":
        if args.name not in reviews:
            raise ValueError("未命中待复核事项")
        source(args.ref)
        target = reviews.pop(args.name)["task"]
        if target != "*" and cards[target]["scene"]["branch"] != here["branch"]:
            raise ValueError("需在对应工作线的分支复核")
        for name, item in [*cards.items(), *data["retired"].items()]:
            if target in ("*", name):
                item["recheck"] = short(args.ref, 512)
        print("已关闭复核。受影响的工作线须核对后重新保存", args.ref)
    elif cmd == "edit":
        edit_doc(args, data)
        return
    elif cmd in {"pin", "unpin"}:
        write_anchor(args, here)
        return
    if erased and erase_note:
        private_notes.discard(erase_note)
        if existing(private_notes.path_for(erase_note)):
            raise ValueError("未通过本地清除复核，保留定位。勿读取正文")
    changed = private_saved or flush(data)
    if erased:
        saved = state()
        if (saved != data or args.name in saved["cards"] or args.name in saved["retired"]
                or not any(x.get("erased") == lifecycle.key_id(saved, args.name)
                           and lifecycle.same_branch(x, saved, here) for x in saved.get("closed", []))
                or erase_note and (existing(private_notes.path_for(erase_note))
                                   or any(c.get("note", {}).get("slot") == erase_note["slot"]
                                          for c in saved["cards"].values()))):
            raise ValueError("未通过本地清除复核，不能报告已删除。勿读取正文")
    if data["format"] >= 6:
        print("含独立判据或受保护便笺，旧版无法读取。回退须保留本地状态并使用兼容版。")
    if data["format"] == 5:
        print("存在仅留档记录或长线索，旧版无法读取。回退请使用兼容版本，勿为降级恢复待办。")
    if cmd == "retire" and args.close and args.summary is None and not args.keep_topic:
        print("只保留撤销位置，未保存具体结论和依据。后续无法据此判断原问题为何撤回。")
    if cmd == "retire" and args.withdrawn and not args.erase:
        print("已登记匿名撤回。未执行清除，不能证明副本已删除。")
    if cmd == "retire" and args.erase:
        kept = any(x.get("withdrawn") and lifecycle.matches(x, data, args.name)
                   and lifecycle.same_branch(x, data, here) for x in data.get("closed", []))
        print("已清除该线本地交接及引用。已复核指定对象。" if erased else "本分支已无该键明文，不能据此证明此前已删除。",
              "保留防误重开指纹和匿名撤回决定。" if kept else "仅保留防误重开指纹。",
              "其他记录、Git 和备份未改。")
    if cmd == "save" and args.also_cue is not None:
        print("两项已一并写入。新增项只存待核线索，未继承进度或权限。")
    if cmd == "save" and args.name in cards and cards[args.name].get("record_only"):
        print(lifecycle.NO_ACTION, "若另获明确委托，用 --resume-work 和完整交接恢复待办。")
    if cmd == "retire" and args.withdrawn and data.get("screened"):
        print("仍有便笺隔离待核，尚未删除。")
    if cmd == "save" and args.supersede:
        print("已排除旧候选", args.supersede, "，其他工作不变。")
    if cmd == "save" and cards.get(args.name, {}).get("conflict"):
        print("未决冲突已保留。收到明确选择前不得交付本项。")
    elif cmd == "save" and args.clear_boundary is not None and not args.ref:
        print("已按口述撤回范围提醒。未改判据、进度或其他工作，不代表取得授权。")
    elif cmd == "save" and args.rule is not None:
        print("已登记判据摘要。分类来自记录者，不验证用户身份、原话或许可。未修订的范围不变。")
    elif cmd == "save" and args.reported is not None:
        print("已登记历史口述。未改变判据、范围或进度。")
    elif cmd == "save" and args.temporary is not None:
        print("已暂记", args.name, "。改写保存完整新意，清除只认原编号，不把对话轮次当编号。")
    elif cmd == "save" and not args.ref:
        if args.record_only and not args.cue and not args.boundary:
            print("未重核原进度和限制。")
        elif args.forget_cue:
            print("已清除仅有口述的本地交接及标识。保留防误重开指纹，不判定行动状态。其他记录未改。")
            if args.boundary is not None:
                print("附带的范围文字未保存。原限制未解除，不得续办。另有独立限制请按授权单独维护。")
        elif args.summary and not args.hold:
            print("仅更新暂停期间允许转述的摘要。停查依据、范围和原进度均未改变。")
        elif (args.cue and not args.hold and cards[args.name].get("held")
              and not cards[args.name].get("unverified")):
            print("仅更正停查对象，停查依据及范围不变。原进度未重核，对象变化时不沿用旧摘要。")
        elif args.replaces and args.boundary is None:
            print("只更正待核回访对象。工作范围和暂停状态不变，未保存更正说明。")
        elif args.hold and args.hold != "verbal":
            print("已登记暂停依据，未更新进度或下一步。", args.hold)
        elif args.cue and args.boundary is None and not args.hold and not cards[args.name].get("unverified"):
            print("仅更新待核回访，原进度和限制未重核。已移除原操作。" if changed and cards[args.name].get("scope_only")
                  else "回访线索未变，原进度和限制未重核。")
        elif cards[args.name].get("scope_only") and not args.hold:
            print("已更新待核线索与范围。" if args.cue else "只登记当前范围。", "已移除原操作。保留原进度待核。")
        elif cards[args.name].get("unverified"):
            print("仅保留待核回访及其限制。未保存进度、结果或下一步，未核实授权。")
        else:
            print("已登记口述暂停，保留此前的原件和进度，不恢复旧操作。")
    if follow:
        follow_line(args, data, here, removed, closed_before)
    print(cmd, "已更新" if changed else "内容相同，未重复写入", "· 本地修订", data.get("revision", 0))


def decision(value: str) -> str:
    """只核实决定的位置，决定的语义须由接手者判断。"""
    value = short(value, 512)
    if value == "verbal":
        return value
    try:
        ref = short(cli_reference(value), 512)
    except argparse.ArgumentTypeError as exc:
        raise ValueError(str(exc)) from exc
    source(ref)
    return ref


def cli_reference(value: str) -> str:
    """单行引用与同一起止行共用存储格式。"""
    path, _, span = value.rpartition(":")
    if not path or not re.fullmatch(r"[0-9]+(?:-[0-9]+)?", span):
        raise argparse.ArgumentTypeError("原件格式须为 相对路径:行号 或 相对路径:起行-止行")
    return value if "-" in span else f"{value}-{span}"


def cli_key(value: str) -> str:
    try:
        return key(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    actions = p.add_subparsers(dest="cmd", required=True)
    for cmd in ("plan", "enable"):
        q = actions.add_parser(cmd)
        q.add_argument("--docs", action="append", default=[], metavar="DIR")
        if cmd == "enable":
            q.add_argument("--approved", required=True)
    q = actions.add_parser("status")
    q.add_argument("name", type=cli_key, nargs="?", help="只查看指定键的本地交接，不查原件")
    actions.add_parser("disable", help="撤销自动维护范围并关闭启动提示")
    q = actions.add_parser("resume")
    q.add_argument("name", type=cli_key, nargs="?")
    q.add_argument("--evidence", action="store_true")
    q = actions.add_parser("inspect")
    q.add_argument("path")
    for cmd in ("save", "retire", "restore", "flag", "resolve", "pin", "unpin", "edit"):
        q = actions.add_parser(cmd)
        q.add_argument("--base", required=True, help="本次读取的工作区版本")
        if cmd != "edit":
            q.add_argument("name", type=cli_key)
        if cmd == "restore":
            q.add_argument("--independent", action="store_true", help="负责人明确确认与撤回无关，仅解除指定便笺的隔离")
        if cmd in ("save", "retire"):
            q.add_argument("--follow", nargs="*", metavar="独立键及线索",
                           help="清除时另存一条明确继续的独立待核线索，不复用原任务内容")
        if cmd == "save":
            for field in ("goal", "done", "pending", "next"):
                q.add_argument("--" + field)
            q.add_argument("--ref", type=cli_reference, action="append", default=[],
                           help="完整交接的支持原件。可单独登记待核回访、工作范围或暂停")
            uses = q.add_mutually_exclusive_group()
            uses.add_argument("--uses", action="append", type=cli_key, default=[])
            uses.add_argument("--clear-uses", action="store_true", help="解除全部关联约束")
            q.add_argument("--also-cue", nargs=2, metavar=("独立键", "待核线索"),
                           help="同时新建独立口述线索，不可覆盖旧键。任一项失败则两项都不改")
            q.add_argument("--supersede", type=cli_key, help="改写判据时一并关闭被明确排除的独立口述候选键")
            q.add_argument("--conflict", help="仍待用户澄清的选择，暂停本项旧操作，限 160 字")
            q.add_argument("--settle", choices=("verbal",), help="明确裁决后配完整 --rule 解除冲突")
            q.add_argument("--origin-turn", type=int, help="仅首次托管且来源轮号可靠时提供，非便笺编号")
            q.add_argument("--rule", help=f"明确要求的完整摘要，限 {lifecycle.MAX_RULE} 字。同键整体替换，保留未改条件，不作授权")
            q.add_argument("--new-work", metavar="工程文件", help="新口述判据对应的已跟踪文件路径，只核对文件身份，须附 --asked 业务要求")
            basis.options(q)
            cue = q.add_mutually_exclusive_group()
            cue.add_argument("--temporary", help="只为受托暂记的独立便笺。限 200 字，键为 memo 加序号，改写沿用原键")
            cue.add_argument("--cue", help=f"回访说法、对象与具体现象，最多 {lifecycle.MAX_CUE} 字")
            cue.add_argument("--forget-cue", action="store_true", help="仅口述线索可单独清除，有进度时须同时重写相关字段")
            boundary = q.add_mutually_exclusive_group()
            boundary.add_argument("--boundary", help="用户指定的交付条件原话、持续限制和来源，不含本次运行环境，限 160 字")
            boundary.add_argument("--clear-boundary", help="全部解除的原件行号或 verbal。仅口述交接可单用 verbal，不与判据混写")
            q.add_argument("--replaces", help="旧范围配 --boundary，限 80 字。单独更正待核 --cue 时不留旧说明")
            q.add_argument("--summary", help="停查时允许保留的历史事实和未知项，限 160 字")
            purpose = q.add_mutually_exclusive_group()
            purpose.add_argument("--record-only", action="store_true", help="仅留档供查询，移除下一步，不列入待办")
            purpose.add_argument("--resume-work", action="store_true", help="另获委托后以完整交接恢复留档工作")
            phase = q.add_mutually_exclusive_group()
            phase.add_argument("--hold", help="明确暂停的原件行号或 verbal")
            phase.add_argument("--lift", help="明确解除暂停的原件行号或 verbal")
            q.add_argument("--reopen", action="store_true", help="按新决定重新开立已撤销键")
        if cmd == "retire":
            archive = q.add_mutually_exclusive_group()
            archive.add_argument("--close", help="撤销并清除交接，填写原件行号或 verbal")
            archive.add_argument("--forget-cue", action="store_true", help="清除已撤销线的旧主题")
            archive.add_argument("--erase", action="store_true", help="默认仅清除无范围且未停查的便笺")
            q.add_argument("--erase-kind", choices=("note", "scoped", "work", "hold", "closed"),
                           help="明确要求整项遗忘时区分便笺、带范围口述、工作、停查、结案。类型不符不删除")
            q.add_argument("--erase-check", help="仅在用户点名整项后，用 status 键 核对本地对象并取得核对码")
            marker = q.add_mutually_exclusive_group()
            marker.add_argument("--withdrawn", action="store_true", help="单独用新中性键只记匿名撤回，合用 --erase 才清除指定交接")
            marker.add_argument("--forget-withdrawal", action="store_true", help="明确要求忘记既有匿名撤回决定")
            history = q.add_mutually_exclusive_group()
            history.add_argument("--keep-topic", action="store_true", help="撤销时保留一条失效的辨认线索")
            history.add_argument("--summary", help="撤销时允许保留的对象、已知结果和未知项，限 160 字")
        if cmd == "flag":
            q.add_argument("--task", default="*")
            q.add_argument("--reason", required=True)
        if cmd in {"pin", "resolve"}:
            q.add_argument("--ref", type=cli_reference, required=True)
        if cmd == "pin":
            q.add_argument("--cue", required=True)
            q.add_argument("--until")
        if cmd == "edit":
            q.add_argument("path")
            for field in ("before", "after", "expected"):
                q.add_argument("--" + field, required=True)
    return p


def main() -> int:
    args = parser().parse_args()
    base = root()
    if args.cmd not in {"status", "resume"} and Path.cwd() != base:
        raise ValueError("请从项目根目录执行")
    os.chdir(base)
    data = state()
    if args.cmd == "disable":
        if data["enabled"]:
            with exclusive():
                latest = state()
                latest.update(enabled=False, docs=[])
                flush(latest)
        print("已停用，已撤回目录授权。保留本地历史")
        return 0
    pending: list[str] = []
    here = scene(pending if args.cmd == "resume" else None)
    if args.cmd in {"plan", "enable"}:
        grant(args, data, here)
        return 0
    if not data["enabled"]:
        raise ValueError("未启用交接。请先评估并预览 plan，等待负责人确认")
    ticket = version(data, here)
    if args.cmd in {"status", "resume", "inspect"}:
        print("工作区版本", ticket)
        if args.cmd != "inspect":
            data = lifecycle.visible(data, here)
            if args.name and lifecycle.screened(data, args.name):
                return 1
        if data["format"] >= 6 and args.cmd == "status":
            print("有独立判据或受保护的便笺，旧版无法读取。")
        if data["format"] == 5 and args.cmd == "status":
            print("存在仅留档记录或长线索，旧版无法读取。")
        if args.cmd == "resume":
            code = resume(args, data, here, pending)
            if args.evidence:
                lifecycle.handover_hint(data, here, args.name)
            return code
        if args.cmd == "inspect":
            print("文档版本", digest(source_path(args.path).read_bytes())[:20])
            return 0
        if args.name:
            return local_status(args.name, data, here)
        print("分支", here["branch"], "文档范围", data["docs"])
        current = {n: c for n, c in data["cards"].items() if c["scene"]["branch"] == here["branch"]}
        print("写入用 --base 工作区版本。键限32位小写字母数字或连字符，字母开头。"
              "口述 save 键 --rule 完整现行决定 --asked 指令摘录，不附 --ref。描述、推测不作批准。"
              "只记观察用 --record-only --cue 事实。持续禁阅用 --hold verbal --cue 对象 --boundary 范围，勿查原件。")
        if current:
            print("修订同键，保留未改条件及其原指令片段，写清排除项已取消、无待办。判据最多320字，摘录160字。"
                  "互斥选项未定加 --conflict 问题，明确裁决后 --settle verbal 配完整 --rule。")
        if len(current) > 1:
            print("独立事项分键。另有废止的口述判据，选中项用 --supersede 旧键，或先 retire 旧键 --close verbal。")
        if any(c.get("rule") for c in current.values()):
            print("备选用 save 原键 --reported 值。明确采纳才按原键核对并用 --adopt-reported 配 --asked 和 --rule。")
        print("明确受托才 save memo数字 --temporary 完整短句。更正沿用原编号，先办托管再写业务。"
              "遗忘不读不提正文，retire 键 --erase 默认只清独立便笺，定位不明不猜删。")
        private_notes.directory(current, data, here)
        if not current:
            print("本分支没有活跃交接，不能推断工作状态。")
            empty_hint(data)
        if here["overflow"]:
            print("超过 128 项变更，不确认交接。撤权仍可使用 disable")
        for name, card in current.items():
            print(name, "·", lifecycle.kind_label(card), "·", topic(card))
            lifecycle.show(card)
            if len(current) == 1:
                local_facts(card)
        if current and all(x.get("held") or x.get("record_only") or x.get("temporary")
                           or x.get("rule_pending") or x.get("conflict") for x in current.values()):
            print("现有交接均停查、待核或只留档，无可续办操作。留档缺件不构成待办。")
        if len(current) > 1:
            print("status 键 只显示本地交接，尚未核查原件。追问独立历史时，按对象定向核查允许的原件。独立追问不阻塞其他工作。")
        lifecycle.closed_hint(data, here, None)
        for name, item in data["retired"].items():
            if item["scene"]["branch"] == here["branch"]:
                print("最近移出", key(name), "·", lifecycle.kind_label(item))
        for name, item in data["reviews"].items():
            if item["task"] == "*" or data["cards"][item["task"]]["scene"]["branch"] == here["branch"]:
                print("待复核", name, item["task"], short(item["reason"]))
        return 0
    with exclusive():
        if args.base != ticket or ticket != version(state(), scene()):
            raise ValueError("版本冲突。请重新读取 status 及相关原件，不要强行重试")
        change(args, data, here)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError,
            subprocess.SubprocessError) as exc:
        sys.exit(f"暂停 · {exc}")
