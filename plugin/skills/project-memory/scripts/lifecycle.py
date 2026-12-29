"""同一工作线的回访、暂停及撤销。"""

import re
import subprocess

import basis
import private_notes

from references import HANDOFF_LINES, excerpt, recorded, source
from workspace import check_path, digest, git, plain


BASE_CUE = 140
MAX_CUE = 200
MAX_RULE = 320
NO_ACTION = "仅留档供查询。不产生待办，不按旧操作继续。"


def key_id(data: dict, name: str) -> str:
    """保留工作树内同名重开的检查，不保存原键。"""
    return digest([data["binding"], "key", name])


def branch_id(data: dict, here: dict) -> str:
    return digest([data["binding"], "branch", here["branch"]])


def matches(entry: dict, data: dict, name: str) -> bool:
    return entry.get("name") == name or entry.get("erased") == key_id(data, name)


def same_branch(entry: dict, data: dict, here: dict) -> bool:
    if "erased" in entry:
        return entry["scope"] == branch_id(data, here)
    return entry["branch"] == here["branch"]


def storage_format(data: dict) -> int:
    cards = (*data["cards"].values(), *data["retired"].values())
    if any("reported" in c.get("basis", {}) or "adopted" in c.get("basis", {}) for c in cards):
        return 9
    if any("basis" in c for c in cards):
        return 8
    if any("note" in c or "conflict" in c for c in cards):
        return 7
    if data.get("screened") or any({"temporary", "rule", "rule_pending"} & c.keys() for c in cards):
        return 6
    if (any(c.get("record_only") or len(c.get("cue", "")) > BASE_CUE for c in cards)
            or any(len(e.get("topic", "")) > BASE_CUE for e in data.get("closed", []))):
        return 5
    if (any("erased" in e or "summary" in e for e in data.get("closed", []))
            or any(c.get("scope_only") for c in cards)
            or any(isinstance(c.get("held"), dict) and "summary" in c["held"] for c in cards)):
        return 4
    if any(c.get("unverified") for c in cards):
        return 3
    return min(data["format"], 2)


def validate(data: dict, key, short) -> None:
    allowed = MAX_CUE if data["format"] >= 5 else BASE_CUE
    closed = data.get("closed", [])
    if not isinstance(closed, list) or len(closed) > 6:
        raise ValueError("最近撤销记录异常")
    if data["cards"].keys() & data["retired"].keys():
        raise ValueError("移出记录与活跃交接冲突")
    marked = {key_id(data, n) for n in (*data["cards"], *data["retired"])}
    for entry in closed:
        if "erased" in entry:
            fields = {"erased", "scope"}
            if (data["format"] < 4 or set(entry) not in (fields, fields | {"withdrawn"})
                    or entry.get("withdrawn", True) is not True
                    or any(not isinstance(entry[k], str) or not re.fullmatch(r"[0-9a-f]{64}", entry[k])
                           for k in fields) or entry["erased"] in marked):
                raise ValueError("遗忘记录异常")
            marked.add(entry["erased"])
            continue
        name = key(entry["name"])
        if key_id(data, name) in marked:
            raise ValueError("撤销记录重复")
        marked.add(key_id(data, name))
        if "summary" in entry:
            if data["format"] < 4 or "topic" in entry:
                raise ValueError("结案摘要与旧主题冲突")
            short(entry["summary"], 160)
        if not entry["branch"]:
            raise ValueError("撤销记录缺少分支")
        short(entry["ref"], 512)
        if "topic" in entry:
            short(entry["topic"], allowed)
    if data["format"] < storage_format(data):
        raise ValueError("本地格式不支持判据或便笺隔离")
    screens = data.get("screened", [])
    if not isinstance(screens, list) or len(screens) != len(set(screens)):
        raise ValueError("待核便笺标记异常")
    eligible = set()
    slots: set[str] = set()
    for name, card in (*data["cards"].items(), *data["retired"].items()):
        if "rule" in card:
            short(card["rule"], MAX_RULE)
        if "basis" in card:
            basis.validate(card, short)
        if "rule_head" in card and ("rule" not in card or not re.fullmatch(
                r"[0-9a-f]{40}(?:[0-9a-f]{24})?", card["rule_head"])):
            raise ValueError("判据记录时的版本异常")
        if "rule_pending" in card and card["rule_pending"] is not True:
            raise ValueError("判据复核标记异常")
        if "conflict" in card:
            short(card["conflict"], 160)
            if card.get("temporary") or card.get("record_only") or not card.get("rule"):
                raise ValueError("待澄清事项须绑定工作判据")
        if "note" in card:
            if not card.get("temporary") or "cue" in card:
                raise ValueError("私人暂记不得另存正文")
            private_notes.validate(card["note"], slots)
        if "temporary" in card:
            if (card["temporary"] is not True or not memo_key(name) or erase_kind(card) != "note"
                    or not ({"cue", "note"} & card.keys()) or card.get("record_only")):
                raise ValueError("临时便笺不能附带工作或权限")
        if screenable(card):
            eligible.add(key_id(data, name))
        if "record_only" in card and (card["record_only"] is not True or
                                     "next" in card and card["next"] != NO_ACTION):
            raise ValueError("留档记录不能带有待办操作")
        if "scope_only" in card:
            if (data["format"] < 4 or card["scope_only"] is not True or "next" in card
                    or card.get("unverified") or "boundary" not in card):
                raise ValueError("范围变更不能沿用旧操作")
        if card.get("unverified"):
            if (data["format"] < 3 or not ({"rule", "cue", "note"} & card.keys()) or card["refs"] or card["uses"]
                    or any(k in card for k in ("next", "done", "pending", "prior"))):
                raise ValueError("待核线索不能含有执行事实或行动建议")
        if "cue" in card:
            short(card["cue"], allowed)
        if "boundary" in card:
            short(card["boundary"], 160)
        if "replaces" in card:
            if "boundary" not in card:
                raise ValueError("缺少现行工作边界")
            short(card["replaces"], 80)
        if "prior" in card:
            short(card["prior"]["loc"], 512)
            short(card["prior"]["head"], 64)
            short(card["prior"]["digest"], 64)
        if "held" in card:
            marker = card["held"]
            if marker is not True:
                short(marker["ref"], 512)
                short(marker["head"], 72)
                if "summary" in marker:
                    if data["format"] < 4:
                        raise ValueError("停查摘要格式异常")
                    short(marker["summary"], 160)
    if set(screens) - eligible:
        raise ValueError("待核便笺缺失或已混入工作")


def memo_key(name: str) -> bool:
    return re.fullmatch(r"memo-?[1-9][0-9]*", name) is not None


def lead(args, here: dict, old: dict) -> dict:
    """不重写进度，只登记待核线索、限制或暂停。"""
    if (args.uses or args.clear_uses or args.lift or args.reopen or args.clear_boundary
            or args.forget_cue):
        raise ValueError("缺原件时不能解除、重开或改动关联依据")
    if old and args.record_only and all(v is None for v in (
            args.goal, args.done, args.pending, args.next, args.cue, args.rule, args.boundary, args.replaces)):
        return old.copy()
    if old.get("held") and not old.get("unverified") and args.cue and not args.hold:
        if any(v is not None for v in (args.goal, args.done, args.pending, args.next,
                                       args.summary, args.boundary, args.replaces)):
            raise ValueError("停查中单独更正对象只填写 --cue，不能同时换范围或改进度")
        return old.copy()
    if old and not old.get("unverified"):
        if args.hold:
            return old.copy()
        if (args.boundary is not None or args.cue is not None or args.rule is not None or args.conflict) and all(v is None for v in (
                args.goal, args.done, args.pending, args.next, args.summary)):
            if (args.boundary is None and args.cue in (None, old.get("cue"))
                    and args.rule in (None, old.get("rule")) and not old.get("rule_pending")):
                return old.copy()
            card: dict = dict(old, scope_only=True)
            card.setdefault("boundary", "交接未列明权限范围。按现行依据核实，不推断授权。")
            card.pop("next", None)
            return card
        raise ValueError("修改进度须有 --ref。仅更新口述回访或范围可用 --cue、--boundary，不写进度。暂停用 --hold")
    if not old and args.hold and not args.cue:
        raise ValueError("首次停查请用 --cue 指明口述对象，--boundary 注明限制和解除条件，不必打开原件")
    if not (args.cue or args.rule) and not ((old.get("cue") or old.get("rule")) and (args.hold or args.boundary or args.conflict)):
        raise ValueError("完整交接须有 --ref。无原件的新回访可单独指定 --cue")
    if old.get("recheck") and not args.hold:
        raise ValueError("复核后的更新须引用原件")
    return old.copy() if old else dict(unverified=True, goal="待核口述线索", refs={}, uses=[], scene=here)


def update_summary(args, old: dict, short) -> None:
    """仅更新已获准转述的暂停摘要，不改变停查依据。"""
    marker = old.get("held")
    if not isinstance(marker, dict) or "summary" not in marker:
        raise ValueError("只有已登记的停查摘要可单独更新")
    if (args.ref or args.uses or args.clear_uses or args.forget_cue or args.reopen
            or any(v is not None for v in (args.goal, args.done, args.pending, args.next,
                                           args.cue, args.boundary, args.replaces,
                                           args.clear_boundary, args.lift))):
        raise ValueError("单独更新停查摘要不得夹带其他变动")
    marker["summary"] = short(args.summary, 160, "--summary")


def clear_oral_boundary(args, data: dict, card: dict) -> None:
    """仅撤回口述范围提醒，不改判据或停查。"""
    if (args.clear_boundary != "verbal" or not card.get("unverified") or not card.get("boundary")
            or card.get("recheck") or card.get("held") or card.get("rule_pending") or card.get("record_only")
            or any(r["task"] in ("*", args.name) for r in data["reviews"].values())):
        raise ValueError("不能单独解除。先核对原范围、停查、复核和原件。仅获准本次操作时请用 --boundary 写明现行范围")
    if (args.ref or args.uses or args.clear_uses or args.forget_cue or args.reopen
            or args.record_only or args.resume_work or any(v is not None for v in (
                args.goal, args.done, args.pending, args.next, args.rule, args.cue, args.temporary,
                args.replaces, args.hold, args.lift, args.summary, args.also_cue, args.follow))):
        raise ValueError("更新判据和解除限制不可混写，本次未改。仅放行指定工作用 --boundary 更新范围，"
                         "原限制全部解除才单用 --clear-boundary verbal。另有判据变化时只写明确修订")
    card.pop("replaces", None)
    if card.get("rule"):
        del card["boundary"]
    else:
        card["boundary"] = "原范围提醒据口述解除。按当前请求核实，未授予新权限。"


def check_revision(args, data: dict, here: dict, old: dict) -> None:
    """未决冲突只在明确裁决后解除，排除只影响点名的旧候选。"""
    if old.get("conflict") and (args.record_only or args.clear_boundary or args.reopen):
        raise ValueError("先处理未决冲突，不能靠留档、重开或解除限制跳过")
    if not any(x is not None for x in (args.conflict, args.settle, args.supersede)):
        return
    if (args.temporary is not None or args.record_only or args.resume_work or args.hold or args.lift
            or args.summary is not None or args.clear_boundary or args.reopen or args.forget_cue
            or args.also_cue or old.get("held") or old.get("record_only") or old.get("temporary")
            or any(r["task"] in ("*", args.name) for r in data["reviews"].values())):
        raise ValueError("决定变更不可与停查、清除、复核、留档或另存混用")
    if args.conflict is not None:
        if not (args.rule or old.get("rule")) or args.supersede or args.settle:
            raise ValueError("不确定时只记录受影响的判据和待澄清问题，不排除其他项")
    if args.settle is not None and not (args.settle == "verbal" and old.get("conflict") and args.rule):
        raise ValueError("仅对已记录的冲突，按用户明确答复用 --settle verbal 和完整 --rule")
    if args.supersede:
        prior = data["cards"].get(args.supersede, {})
        if (not args.rule or args.name == args.supersede or not prior.get("unverified")
                or not prior.get("rule") or prior["scene"]["branch"] != here["branch"]
                or old.get("conflict") and not args.settle
                or any(prior.get(k) for k in ("held", "recheck", "record_only", "rule_pending", "conflict"))
                or any(r["task"] == args.supersede for r in data["reviews"].values())):
            raise ValueError("只可排除已明确终止的本分支独立口述候选。冲突、停查或复核未解时保留原状")


def save_slot(args, data: dict, here: dict) -> dict | None:
    """读原件前核对工作线是否可写。"""
    old = data["cards"].get(args.name, {})
    if args.origin_turn is not None and args.temporary is None:
        raise ValueError("仅首次私人托管可注明可靠的来源轮次")
    check_revision(args, data, here, old)
    basis.check(args, old)
    if args.new_work is not None:
        if old or not args.rule or not args.asked or args.temporary is not None:
            raise ValueError("仅新建独立业务判据可用 --new-work 工程路径，须同时提供 --asked 明确业务要求")
        path = check_path(args.new_work)
        if (not plain(path) or path.name.casefold() == "project_memory.md"
                or git("ls-files", "-z", "--", ":(literal)" + args.new_work) != args.new_work + "\0"):
            raise ValueError("未写入。新业务须指向已跟踪的工程文件。若是更正托管，按原编号 --temporary")
    if args.temporary is not None:
        if (not memo_key(args.name) or old and not old.get("temporary") or old.get("recheck")
                or args.ref or args.uses or args.clear_uses or args.reopen or args.record_only
                or args.resume_work or any(v is not None for v in (
                    args.goal, args.done, args.pending, args.next, args.rule, args.boundary, args.replaces,
                    args.clear_boundary, args.hold, args.lift, args.summary, args.also_cue, args.follow))):
            raise ValueError("仅可单用 save memo编号 --temporary 一句，不能与工作混存或替换普通交接")
    elif (not old and args.rule and not args.ref and not args.new_work
          and any(c.get("temporary") and c["scene"]["branch"] == here["branch"] for c in data["cards"].values())):
        raise ValueError("未写入。有私人托管，摘录不能区分对象。更正按原编号 --temporary。仅独立新工作附 --ref 原件或 --new-work 工程路径 和 --asked 业务要求")
    elif old.get("temporary"):
        raise ValueError("临时便笺只可按原编号单用 --temporary 改写，清除用 retire 原编号 --erase")
    if args.rule is not None and (old.get("held") or args.hold or args.lift or args.summary is not None
                                  or args.forget_cue or args.also_cue):
        raise ValueError("更正判据须与暂停、解除、遗忘及另存分开")
    if args.record_only or args.resume_work:
        if args.reopen or args.summary or args.forget_cue or args.hold:
            raise ValueError("留档或恢复待办须与结案重开、遗忘、暂停分开登记")
        if args.resume_work and not (old.get("record_only") and args.ref and args.next):
            raise ValueError("恢复留档工作须先核实新委托，填写完整交接与原件")
    if old.get("held") and args.ref and not args.lift:
        raise ValueError("已停查，不读取进度原件。已明确的口述更正可单用 --cue 保存完整线索，重核进度须先明确解除")
    if args.name in data["retired"]:
        raise ValueError("最近移出的工作线须先明确 restore 或确认撤销")
    closed = next((r for r in data.get("closed", []) if matches(r, data, args.name)), None)
    if closed:
        if not same_branch(closed, data, here) or not args.reopen:
            if "erased" in closed:
                raise ValueError("已遗忘此交接，不能推断工作状态。核实新依据后才可用 --reopen 从头建立")
            raise ValueError("此键已撤销。核实本分支重新开立依据后才可用 --reopen 建立全新交接")
        if "erased" in closed and not args.boundary:
            raise ValueError("遗忘后不能继承旧范围。核实新授权后请用 --boundary 明示新范围")
    elif args.reopen:
        raise ValueError("未找到本分支近期撤销记录，不能用 --reopen")
    return closed


def transition(args, data: dict, here: dict, card: dict, short) -> None:
    """进度换新，回访约定与暂停状态各自延续。"""
    old = data["cards"].get(args.name, {})
    closed = save_slot(args, data, here)
    if closed:
        data["closed"].remove(closed)
    if args.rule is not None:
        card["rule"] = short(args.rule, MAX_RULE, "--rule")
        card.pop("rule_pending", None)
    else:
        for field in ("rule", "rule_pending"):
            if field in old:
                card[field] = old[field]
    basis.update(args, old, card, here, short)
    if args.conflict is not None:
        card["conflict"] = short(args.conflict, 160, "--conflict")
    elif args.settle is not None:
        card.pop("conflict", None)
    elif "conflict" in old:
        card["conflict"] = old["conflict"]
    card.pop("conflict_draft", None)
    if args.conflict is not None and args.rule is not None:
        card["conflict_draft"] = digest([card["conflict"], card["rule"]])
    elif (args.conflict is None and args.rule is None and not args.settle
          and old.get("conflict_draft") and old.get("conflict")):
        card["conflict_draft"] = old["conflict_draft"]
    if "rule" in card:
        if card["rule"] != old.get("rule") or args.rule is not None and old.get("rule_pending"):
            card.pop("rule_head", None)
            if re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", here["head"]):
                card["rule_head"] = here["head"]
        elif "rule_head" in old:
            card["rule_head"] = old["rule_head"]
    if args.cue is not None:
        card["cue"] = short(args.cue, MAX_CUE, "--cue")
    elif not args.forget_cue and "cue" in old:
        card["cue"] = old["cue"]
    if "cue" in card and "cue" in old:
        changed = {loc: value for loc, value in old["refs"].items()
                   if value != card["refs"].get(loc)}
        if changed:
            loc = next(iter(changed))
            card["prior"] = dict(head=old["scene"]["head"], loc=loc, digest=changed[loc])
        elif "prior" in old:
            card["prior"] = old["prior"]
    if args.replaces is not None and args.boundary is None:
        # 口述对象更正不改变范围，不保留旧称。
        if (not old.get("unverified") or not card.get("unverified") or args.hold
                or not args.cue or card["cue"] == old.get("cue")):
            raise ValueError("替代旧范围时请用 --boundary 明示完整现行范围")
        short(args.replaces, 80, "--replaces")
    if args.boundary is not None:
        card.pop("replaces", None)
        card["boundary"] = short(args.boundary, 160, "--boundary")
        if args.replaces is not None:
            card["replaces"] = short(args.replaces, 80, "--replaces")
            if card["boundary"] == card["replaces"]:
                raise ValueError("新旧范围相同，请核实更正")
    elif not args.clear_boundary and "boundary" in old:
        card["boundary"] = old["boundary"]
        if "replaces" in old and not args.forget_cue:
            card["replaces"] = old["replaces"]
    if args.summary is not None and (not args.hold or args.forget_cue):
        raise ValueError("停查摘要须与 --hold 一起登记，不可同时清除线索")
    if args.hold:
        card["held"] = dict(head=here["head"], ref=args.hold)
        if args.summary is not None:
            card["held"]["summary"] = short(args.summary, 160, "--summary")
    elif old.get("held") and not args.lift:
        card["held"] = old["held"]
    if isinstance(card.get("held"), dict) and not args.summary:
        old_hold = old.get("held")
        if args.forget_cue or (args.cue and args.cue != old.get("cue")):
            card["held"].pop("summary", None)
        elif isinstance(old_hold, dict) and "summary" in old_hold:
            card["held"]["summary"] = old_hold["summary"]
    if args.record_only or (old.get("record_only") and not args.resume_work):
        card["record_only"] = True
        if "next" in card:
            card["next"] = NO_ACTION
    if "cue" in card or "held" in card or "boundary" in card or card["uses"]:
        data["format"] = 2
    if args.supersede:
        close(args.supersede, data, here, "verbal", summary="原候选已明确排除，不再执行，不作为待办。")
    data["cards"][args.name] = card


def check_amendment(prior: dict, here: dict, ref: str) -> None:
    """更换结案出处时，只接收本分支后来变动的原件。"""
    name = ref.rsplit(":", 1)[0]
    if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", prior["head"]):
        raise ValueError("原结案版本无法核实")
    try:
        git("merge-base", "--is-ancestor", prior["head"], here["head"], timeout=2)
        recorded(here["head"], name, source(ref)[0])
        if prior["ref"] not in ("verbal", ref):
            changed = git("diff", "--no-ext-diff", "--no-renames", "--name-only", "-z",
                          prior["head"], here["head"], "--", ":(literal)" + name, timeout=2)
            if not changed:
                raise ValueError("新出处在原结案后未变，请核实签发顺序")
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("无法核实结案版本或更正原件") from exc


def close(name: str, data: dict, here: dict, ref: str, keep: bool = False,
          summary: str | None = None) -> None:
    """关闭行动，摘要与原回访线索只可选留一种。"""
    if keep and summary is not None:
        raise ValueError("结案摘要不保留旧线索")
    entry = dict(name=name, branch=here["branch"], head=here["head"], ref=ref)
    if summary is not None:
        entry["summary"] = summary
    for pending in (data["cards"], data["retired"]):
        if name in pending:
            if pending[name]["scene"]["branch"] != here["branch"]:
                raise ValueError("未命中本分支的工作线")
            if keep and "cue" in pending[name]:
                entry["topic"] = pending[name]["cue"]
            del pending[name]
            break
    else:
        if summary is None:
            raise ValueError("没有可撤销的交接")
        for i, prior in enumerate(data.get("closed", [])):
            if not matches(prior, data, name):
                continue
            if entry == prior:
                return
            if not same_branch(prior, data, here) or "summary" not in prior or ref == "verbal":
                raise ValueError("仅可凭本分支的正式依据更正仍保留的结案摘要")
            check_amendment(prior, here, ref)
            data["closed"][i] = entry
            return
    data["closed"] = [*data.get("closed", [])[-5:], entry]
    data["format"] = 2


def forget(name: str, data: dict, here: dict) -> None:
    """清除结案内容，保留撤销位置。"""
    for item in data.get("closed", []):
        if item.get("name") == name and same_branch(item, data, here):
            item.pop("topic", None)
            item.pop("summary", None)
            return
    raise ValueError("未找到本分支的撤销记录")


def erase_kind(item: dict) -> str:
    if item.get("held"):
        return "hold"
    if not item.get("unverified") or item.get("record_only"):
        return "work"
    return "scoped" if item.get("boundary") or item.get("rule") or item.get("rule_pending") else "note"


def kind_label(item: dict) -> str:
    if item.get("temporary"):
        return "受托临时便笺"
    if item.get("record_only") and not item.get("held"):
        return "业务留档，非私人托管"
    return {"hold": "停查", "work": "工作交接", "scoped": "带范围口述", "note": "独立便笺"}[erase_kind(item)]


def screenable(card: dict) -> bool:
    return erase_kind(card) == "note" and not card.get("record_only")


def screen_notes(data: dict, here: dict) -> None:
    """撤回对象不确定时，隔离本分支无范围便笺，不代替清除。"""
    hidden = set(data.get("screened", []))
    for name, card in (*data["cards"].items(), *data["retired"].items()):
        if screenable(card) and card["scene"]["branch"] == here["branch"]:
            hidden.add(key_id(data, name))
    if hidden:
        data["screened"] = sorted(hidden)


def screened(data: dict, name: str) -> bool:
    return bool(data.get("screened")) and key_id(data, name) in data["screened"]


def unscreen(data: dict, name: str) -> None:
    if screened(data, name):
        data["screened"].remove(key_id(data, name))
        if not data["screened"]:
            del data["screened"]


def visible(data: dict, here: dict) -> dict:
    """未知撤回对象不显示键名、内容或关联复核。"""
    blocked = {n for n, c in (*data["cards"].items(), *data["retired"].items())
               if c["scene"]["branch"] == here["branch"] and screened(data, n)}
    if not blocked:
        return data
    print("撤回对象尚待核实，已隔离", len(blocked), "条便笺，尚未删除。勿猜测或回查内容。"
          "确认原键才 retire 原键 --erase，负责人确认无关才 restore 原键 --independent。")
    return dict(data, cards={n: c for n, c in data["cards"].items() if n not in blocked},
                retired={n: c for n, c in data["retired"].items() if n not in blocked},
                reviews={n: r for n, r in data["reviews"].items() if r["task"] not in blocked})


def mark_withdrawn(name: str, data: dict, here: dict) -> None:
    """仅登记匿名撤回，不覆盖同名交接或历史决定。"""
    closed = data.get("closed", [])
    marker = dict(erased=key_id(data, name), scope=branch_id(data, here), withdrawn=True)
    if marker in closed:
        return
    if (name in data["cards"] or name in data["retired"]
            or any(matches(entry, data, name) for entry in closed)):
        raise ValueError("仅登记匿名撤回须用未占用的中性键，不清除既有记录")
    screen_notes(data, here)
    data["closed"] = [*closed[-5:], marker]


def erase_check(name: str, data: dict, here: dict, item: dict) -> str:
    """整项清除核对码随目标、分支和本地修订变化。"""
    return digest(["erase", data["binding"], here["branch"], name, item, data.get("revision", 0)])[:20]


def check_target(name: str, data: dict, here: dict, item: dict, check: str | None) -> None:
    if check != erase_check(name, data, here, item):
        raise ValueError("未删除。整项清除核对码缺失或已失效。未明确指定整项时保留工作，不用它替代便笺。")


def erase(name: str, data: dict, here: dict, withdrawn: bool = False,
          forget_withdrawal: bool = False, kind: str = "note", check: str | None = None) -> bool:
    """重复清除保留已获准的匿名撤回决定。"""
    marker: dict = dict(erased=key_id(data, name), scope=branch_id(data, here))
    if withdrawn:
        marker["withdrawn"] = True
    closed = data.get("closed", [])
    for i, entry in enumerate(closed):
        if matches(entry, data, name):
            if not same_branch(entry, data, here):
                raise ValueError("未命中本分支的工作线")
            if "erased" not in entry and kind != "closed":
                raise ValueError("清除类型与结案记录不符。未删除，勿凭相似文字或排除法更换目标")
            if entry.get("withdrawn") and not forget_withdrawal:
                marker["withdrawn"] = True
            elif forget_withdrawal and "erased" not in entry:
                raise ValueError("仅可移除已匿名的决定，原交接未改")
            if "erased" not in entry:
                check_target(name, data, here, entry, check)
            closed[i] = marker
            return "erased" not in entry
    if forget_withdrawal:
        raise ValueError("没有匹配的匿名记录，其他交接未改")
    for pending in (data["cards"], data["retired"]):
        if name in pending and pending[name]["scene"]["branch"] == here["branch"]:
            if erase_kind(pending[name]) != kind:
                raise ValueError("清除类型与交接不符。未删除。找不到目标时保留其他交接，不要换类型重试或移除范围。")
            if kind != "note":
                check_target(name, data, here, pending[name], check)
            unscreen(data, name)
            del pending[name]
            data["closed"] = [*closed[-5:], marker]
            return True
    if withdrawn and kind == "note" and name not in data["cards"] and name not in data["retired"]:
        screen_notes(data, here)
        data["closed"] = [*closed[-5:], marker]
        return False
    raise ValueError("未找到本分支的交接，不能声称已删除")


def forget_lead(args, data: dict, here: dict) -> None:
    """仅有口述时清除线索及标识，不推断行动状态。"""
    old = data["cards"].get(args.name, {})
    if not old.get("unverified"):
        raise ValueError("仅口述交接可单用 --forget-cue。有进度请重写含线索的字段，整项遗忘用 retire --erase")
    if (old.get("held") or old.get("recheck")
            or any(r["task"] in ("*", args.name) for r in data["reviews"].values())):
        raise ValueError("停查或复核仍有效，未清除。先核实保留范围，不得复述或回查原件")
    if (args.uses or args.clear_uses or args.reopen or any(v is not None for v in (
            args.goal, args.done, args.pending, args.next, args.replaces,
            args.clear_boundary, args.hold, args.lift, args.summary))):
        raise ValueError("单独清除口述线索不能同时更改进度或范围")
    erase(args.name, data, here)


def handover_hint(data: dict, here: dict, name: str | None) -> None:
    """多线交班只提示状态类别，不展开其他任务。"""
    cards = {k: c for k, c in data["cards"].items() if c["scene"]["branch"] == here["branch"]}
    if not any(not c.get("held") and not c.get("temporary") and not c.get("rule_pending") and not c.get("conflict")
               and not c.get("record_only") and (not name or k == name) for k, c in cards.items()):
        return
    closed = [x for x in data.get("closed", []) if same_branch(x, data, here)]
    held = any(c.get("held") for c in cards.values())
    if not (held or closed):
        return
    scope = "仍停查的工作不查原件。" if held else ""
    print("交班核对（仅限获准内容）", scope + "核实更正前后对象、比对依据和原限制。"
          "只报告影响当前行动的差异。回顾已结事项时单查对应键，不恢复操作。")


def closed_hint(data: dict, here: dict, name: str | None, evidence: bool = False) -> bool:
    found = hidden = erased = withdrawn = False
    focus = not name and any(c["scene"]["branch"] == here["branch"] for c in data["cards"].values())
    for item in reversed(data.get("closed", [])):
        if not same_branch(item, data, here) or name and not matches(item, data, name):
            continue
        if "erased" in item:
            if item.get("withdrawn"):
                withdrawn = True
            else:
                erased = True
            continue
        found = True
        reason = "据交接，撤销来自口述" if item["ref"] == "verbal" else "核对历史位置 " + item["ref"]
        label = "结案摘要" if "summary" in item else "仅供辨认" if item.get("topic") else "未保留主题"
        print("撤销记录", item["name"], "·", item["head"][:12], reason, "·", label)
        if "summary" in item:
            if evidence and not focus:
                print("结案时的交接转述（不证明执行，不可续办）", item["summary"])
        elif not item.get("topic"):
            hidden = True
        elif evidence and not focus:
            print("已失效的旧主题（仅供辨认撤销项，不可续办）", item["topic"])
    if erased or withdrawn:
        print("禁止遍查仓库、猜测被删主题或询问如何重启它。用户点名的另一件事可按对象或现象定向核对允许查阅的原件。如另有明确结案的工作，先按结案处理，不把遗忘当成目标不明。没有任何独立线索才问目标。")
    if withdrawn and data.get("screened"):
        print("已登记匿名撤回，原事项不续办。仍有便笺未清，不能据此认定已删除。不得回查、复述或猜测。")
    elif withdrawn:
        print("已登记匿名撤回。原事项不续办、该条本地交接仅余匿名标记。不证明其他记录已清除。不得回查或复述原对象、标识和细节。")
    if erased:
        print("仅有遗忘记录。可说明清除不决定任务状态或许可，不得从摘要、原件或历史重建和复述。仅核对独立工作。")
    if hidden:
        print("未保留主题的事项只报告撤销与依据，不从历史拼回旧称、现象或细节。")
    if found:
        if focus and evidence:
            print("已结事项不展开。仅在相关且获准时用 resume 键 --evidence 查留存摘要。")
        print("撤销只限所列事项。交接标记不证明判断正确，核对允许查阅的最新决定和适用对象。"
              "若只验收了部分成果或仍在等回件，不得据此宣布整项终止。"
              "已撤销的不把历史缺件列为待办。旧约或补件不能恢复工作，另立新项才可继续。")
    return found or erased or withdrawn


def changed_since_rule(card: dict, here: dict) -> None:
    """只给出口述判据的记录时点，不枚举关联材料。"""
    position = card.get("rule_head")
    if position and position != here["head"] and not (card.get("held") or card.get("rule_pending") or card.get("conflict")
                                                       or card.get("record_only") or card.get("recheck")):
        print("判据摘要记录时的版本", position[:12], "· 不是判据出处。工程又有变更。"
              "判断是否缺件前，按对象核对获准的新变更和同批凭据，可能分散在其他目录。"
              "线索不是完整清单，勿遍查、触碰禁阅材料或重建已删内容。")


def prior_hint(card: dict) -> None:
    """只给出仍可核对的上一处被替换引用，不输出旧操作。"""
    prior = card.get("prior")
    if not prior:
        return
    head = prior["head"]
    loc = prior["loc"]
    try:
        path, span = loc.rsplit(":", 1)
        excerpt(recorded(head, path, prior["digest"]), span, HANDOFF_LINES)
        git("merge-base", "--is-ancestor", head, "HEAD", timeout=2)
    except (ValueError, OSError, subprocess.SubprocessError):
        print("上次被替换的引用无法核对，不能据此推断进展。")
        return
    print("上次被替换的引用（仅查历史，核对变更范围）", head[:12], loc)


def has_draft(card: dict) -> bool:
    """同次登记的争议与口述判据只供定向核对。"""
    return bool(card.get("unverified") and card.get("conflict") and card.get("rule")
                and not any(card.get(k) for k in ("rule_pending", "held", "recheck", "temporary", "record_only",
                                                 "refs", "uses"))
                and card.get("conflict_draft") == digest([card["conflict"], card["rule"]]))


def show(card: dict, evidence: dict | None = None) -> None:
    if card.get("record_only"):
        print(NO_ACTION)
    if card.get("scope_only"):
        print("回访或范围已更新，原操作已移除。按现行依据核实允许继续的部分。")
    if "boundary" in card:
        print("现行工作边界（转述，不授予权限。分清当轮限制、持续限制与交付条件）", card["boundary"])
        if "replaces" in card:
            print("已被替代（仅辨认历史变化，勿反推相反许可。记录移位不改变工作范围）", card["replaces"])
    if card.get("held"):
        marker = card["held"]
        if marker is True:
            position = "旧交接未注明依据"
        else:
            ref = marker["ref"]
            position = marker["head"][:12] + " · " + ("仅据口述" if ref == "verbal" else ref)
        print("交接标记暂停", position, "· 按原决定核实限制对象和解除条件。未经允许勿查资料，不把停查解释为结案。")
        if isinstance(marker, dict) and "summary" in marker:
            print("暂停期间允许转述的摘要（未重查，不授权）", marker["summary"])
    if card.get("temporary"):
        private_notes.hint(card)
        return
    if card.get("conflict"):
        print("未解决的选择，不得按旧条件交付。须先澄清：", card["conflict"])
        if has_draft(card):
            print("点名 resume 键 --evidence 可核对同次口述底稿，保留未受争议影响的条件。")
        print("用户明确决定后才 save 原键 --settle verbal --rule 完整现行判据。补件或继续不能代替选择。")
        return
    if card.get("rule_pending"):
        print("判据修订未存全。旧条件已停用，不续办，核对最新原话后用原键 --rule 保存完整现行条件。")
        return
    if "cue" in card:
        print("原问题线索（以具体对象和现象辨认，非当前进展或授权。旧线索中的缺件须对照后续记录）", card["cue"])
    if "rule" in card:
        print("判据摘要（智能体转述，不证明用户确认或授权）", card["rule"])
        if card.get("basis") and not any(card.get(k) for k in ("held", "record_only", "recheck")):
            if evidence is not None:
                basis.show(card, evidence)
            else:
                print("另有来源说明。仅在允许时用 resume 键 --evidence 核对。")
