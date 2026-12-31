"""判据的来源说明。记录者的分类不构成授权。"""

import re

from workspace import digest


LIMITS = {"asked": 160, "observed": 120, "inferred": 120, "reported": 120}
NOTES = {"observed": "现场描述", "inferred": "智能体推断"}
BREAKS = re.compile(r"[。！？；，：;!?]|(?<!\d)[:,]|[:,](?!\d)")


def options(parser) -> None:
    parser.add_argument("--asked", help="随 --rule 摘录用户明确要求的最小原句，限 160 字，不抄背景")
    parser.add_argument("--observed", help="随 --rule 区分材料或口头描述，注明出处，限 120 字，不当作交付条件")
    parser.add_argument("--inferred", help="随 --rule 区分推算或假设，限 120 字，不能作为决定")
    parser.add_argument("--reported", help="在原工作键暂存可能被后续指代的业务口述，限 120 字。单用不改变要求")
    parser.add_argument("--adopt-reported", action="store_true", help="随完整判据和采纳原话引用同一工作上一次业务口述")
    parser.add_argument("--clear-basis", action="store_true", help="随 --rule 移除该判据的摘录、描述和推断")


def validate(card: dict, short) -> None:
    record = card["basis"]
    if "rule" not in card or not isinstance(record, dict) or record.keys() - LIMITS.keys() - {"adopted"}:
        raise ValueError("来源说明缺少对应判据或含未知类别")
    if "adopted" in record:
        if "asked" not in record:
            raise ValueError("采纳记录缺少对应指示")
        short(record["adopted"], LIMITS["reported"])
    for key in ("asked", "reported"):
        if key in record:
            short(record[key], LIMITS[key])
    for field in NOTES.keys() & record.keys():
        note = record[field]
        if (not isinstance(note, dict) or note.keys() != {"text", "stamp"}
                or not isinstance(note["stamp"], str) or not re.fullmatch("[0-9a-f]{64}", note["stamp"])):
            raise ValueError("现场描述或推断缺少记录时点")
        short(note["text"], LIMITS[field])


def normalized(text: str | None) -> str:
    return "".join((text or "").casefold().split()).rstrip("。！？；，;!?,.")


def copied(text: str | None, weak: set[str]) -> bool:
    """仅匹配完整原句，允许在新判据中明确否定旧推断。"""
    value = normalized(text)
    return value in weak or any(part in weak for part in BREAKS.split(value))


def check(args, old: dict) -> None:
    """同键照搬描述或推断不能变更要求及授权范围。"""
    if args.adopt_reported:
        prior = old.get("basis", {})
        if (not args.rule or not args.asked or args.reported is not None or "reported" not in prior
                or normalized(args.asked) == normalized(prior.get("asked"))
                or any(old.get(k) for k in ("rule_pending", "held", "record_only", "conflict", "recheck"))
                or args.conflict or args.record_only):
            raise ValueError("明确采纳须有同一工作先前口述、不同于旧要求的 --asked 和完整 --rule，不能同时改写口述")
    if args.reported is not None and args.rule is None:
        extra = set(vars(args)) - {"cmd", "base", "name", "reported"}
        if (any(getattr(args, k) not in (None, False, []) for k in extra)
                or not old.get("rule") or any(old.get(k) for k in (
                    "rule_pending", "held", "record_only", "conflict", "recheck"))):
            raise ValueError("仅可在现行工作键单独登记业务口述，不混入私事或更新其他字段")
        return
    supplied = any(getattr(args, key) is not None for key in LIMITS)
    if (supplied or args.clear_basis) and args.rule is None:
        raise ValueError("来源说明只随完整 --rule 保存。仅记录观察用 --record-only --cue")
    if supplied and args.clear_basis:
        raise ValueError("清除来源说明时不可同时补写")
    prior = old.get("basis", {})
    current = {normalized(getattr(args, key)) for key in NOTES if getattr(args, key)} - {""}
    weak = current | {normalized(prior[key]["text"]) for key in NOTES if key in prior}
    if args.reported:
        current.add(normalized(args.reported))
        weak.update(current)
    weak.add(normalized(prior.get("reported")))
    weak.discard("")
    quote = normalized(args.asked)
    if copied(quote, weak):
        raise ValueError("不能把现场描述或推断直接标成要求。只摘录另有的明确指示，勿改写冒充原话")
    for text in (args.rule, args.boundary):
        if copied(text, current):
            raise ValueError("同一句描述或推断不可同时用作判据或范围。请按实际来源归类")
        if copied(text, weak) and (not quote or quote == normalized(prior.get("asked"))):
            raise ValueError("描述或推断不能直接升为判据或限制。若用户已明确采纳，随 --rule 补充本次 --asked 原句")


def update(args, old: dict, card: dict, here: dict, short) -> None:
    """改判据时整体换新来源。复写相同材料不更新记录时点。"""
    prior = old.get("basis", {})
    if args.rule is None:
        if "basis" in old:
            card["basis"] = prior
        return
    supplied = {key: short(getattr(args, key), size, "--" + key)
                for key, size in LIMITS.items() if getattr(args, key) is not None}
    if (not supplied and not args.clear_basis and not args.settle and not old.get("rule_pending")
            and card["rule"] == old.get("rule")):
        card["basis"] = prior
        return
    record = {"adopted": prior["reported"]} if args.adopt_reported else {}
    for key in ("asked", "reported"):
        if key in supplied:
            record[key] = supplied[key]
    for key in NOTES:
        if key in supplied:
            previous = prior.get(key)
            if previous and normalized(previous["text"]) == normalized(supplied[key]):
                record[key] = previous
            else:
                record[key] = dict(text=supplied[key], stamp=digest(here))
    card["basis"] = record


def show(card: dict, here: dict) -> None:
    """仅在允许核对的单项接手中展示来源。"""
    record = card.get("basis", {})
    if "asked" in record:
        print("要求摘录（现行判据的依据，可能含此前仍有效的指令片段。记录者提供，未经独立核验）", record["asked"])
        print("交付前核对净结果。已折入判据的增减、替换或转换只计一次，若原句和结果确有矛盾则先核对。")
    if "adopted" in record:
        print("记录者标注本次指示采纳的口述", record["adopted"])
        print("区分用户选定的参数与工程当前值。口头决定本身不以工程再出具凭证为条件，行动仍须在授权内。")
    if "reported" in record:
        print("先前口述（历史描述，不是当前事实或决定）", record["reported"])
        print("仅在用户明确采纳且对象、指代唯一时，用 --adopt-reported --asked 采纳原话 --rule 完整结果。勿用当前实现补猜。")
    for key, label in NOTES.items():
        note = record.get(key)
        if note:
            if here["overflow"] or note["stamp"] != digest(here):
                print(label, "· 现场已变或核对不全，旧内容不展开。按现行要求重核。")
            else:
                print(label, "（不构成要求或许可）", note["text"])
