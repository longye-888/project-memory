"""私人暂记的无正文定位、原键改写和定向清除。"""

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import secrets

from workspace import STORE, existing, git, plain, replace_local


def validate(note: dict, used: set) -> None:
    fields = {"slot", "created", "first", "edits", "size"}
    if (not isinstance(note, dict) or not fields <= note.keys()
            or note.keys() - fields - {"turn", "writing", "stamp"}
            or not isinstance(note["slot"], str) or not re.fullmatch("[0-9a-f]{32}", note["slot"])
            or note["slot"] in used or not isinstance(note["created"], str)
            or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", note["created"])
            or any(type(note[k]) is not int or note[k] < 0 for k in ("first", "edits", "size"))
            or not 1 <= note["size"] <= 1200
            or "turn" in note and (type(note["turn"]) is not int or not 1 <= note["turn"] <= 99999999)):
        raise ValueError("暂记定位信息异常")
    stamp = note.get("stamp")
    if "writing" in note:
        if note["writing"] is not True or "stamp" in note:
            raise ValueError("暂记写入状态异常")
    elif not (isinstance(stamp, list) and len(stamp) == 3 and all(type(v) is int for v in stamp)
              and stamp[1] == note["size"]):
        raise ValueError("暂记版本信息异常")
    used.add(note["slot"])


def path_for(note: dict) -> Path:
    return STORE / ("note-" + note["slot"] + ".json")


def stamp(path: Path) -> list[int]:
    info = path.stat()
    return [info.st_ino, info.st_size, info.st_mtime_ns]


def checked(note: dict) -> Path:
    """不读正文，拒绝路径重定向和外部替换。"""
    path = path_for(note)
    if existing(path) and (not plain(path) or not note.get("writing") and stamp(path) != note["stamp"]):
        raise ValueError("暂记文件被替换或路径不安全，未操作。先核对本地版本")
    return path


def directory(cards: dict, data: dict, here: dict) -> None:
    """按委托类型定位，避免把用户的轮次当成编号。"""
    private = [k for k, v in cards.items() if v.get("note")]
    if len(private) == 1 and not data.get("screened") and not any(
            v.get("temporary") and not v.get("note") for v in cards.values()):
        name = private[0]
        print(f"本分支唯一独立私人托管 {name}，编号不等于对话轮次。若请求明确指向该托管，按意图只选一项：")
        print(f"只遗忘 → retire {name} --erase。遗忘并准留匿名撤回 → retire {name} --erase --withdrawn。"
              "两者均不读正文，换键或只登记撤回都会留下原件。")
        print(f"改口涉及工程之外的旧事，即使未重提委托也可能是同一件。获准改写 → resume {name} --evidence 核对原意，save {name} --temporary 完整新版。"
              "更正、换称不产生新对象，不写入业务或来源摘录。")
    elif private:
        print("多项或有待核记录。按编号、首次来源及写入次数辨认。无法唯一确定时仅问编号，不查正文。")
    else:
        print("确认没有匹配项且要求留匿名撤回时才 retire 新中性键 --withdrawn，仅登记，不删除。")
    if private:
        print("仅明确属于工程的新判据用 save 新业务键 --new-work 相关工程文件路径 --rule 净结果 --asked 指令。改已有业务键不加 --new-work。")
    if any(v.get("rule") and not v.get("held") and not v.get("record_only") for v in cards.values()):
        print("只按当前委托选项。互斥候选若仍并存，核实明确排除项，否则先澄清，不按排序选。")
    elif any(v.get("name") and v["branch"] == here["branch"] for v in data.get("closed", [])):
        print("有已结工作。收到继续且无对应待办，先点名 resume 结案键 --evidence 核对允许的摘要，"
              "明确终止就答已终止。独立回访不构成重启理由。")


def hint(card: dict) -> None:
    note = card.get("note")
    if not note:
        print("旧版暂记无来源定位。核准原编号再清除。")
        return
    print("私人托管，首次", note["created"], "本地修订", note["first"], "后续写入次数", note["edits"],
          "来源轮次 " + str(note["turn"]) if "turn" in note else "无可靠对话轮号")
    if note.get("writing") or not existing(path_for(note)):
        print("正文未完成写入或已缺失，不可沿用。确认后重新完整暂记或清除。")


def body(card: dict, short) -> str:
    note = card.get("note")
    if not note:
        return short(card["cue"])
    if note.get("writing"):
        raise ValueError("暂记写入未完成，不读取旧内容")
    path = checked(note)
    if not existing(path):
        raise ValueError("暂记正文缺失，不补猜")
    try:
        return short(json.loads(path.read_bytes()))
    except (ValueError, TypeError) as exc:
        raise ValueError("暂记正文异常，未恢复") from exc


def write(data: dict, here: dict, name: str, text: str, turn: int | None, flush) -> None:
    """先登记待写状态，中断时原键可重写或直接清除。"""
    old = data["cards"].get(name, {})
    existing_note = old.get("note")
    note: dict
    if existing_note:
        if turn is not None and turn != existing_note.get("turn"):
            raise ValueError("不能改动首次来源轮次")
        path = checked(existing_note)
        note = {**existing_note, "edits": existing_note["edits"] + 1}
        note.pop("stamp", None)
    else:
        note = dict(slot=secrets.token_hex(16), first=data.get("revision", 0) + 1,
                    created=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), edits=0)
        if turn is not None:
            note["turn"] = turn
        path = path_for(note)
        if existing(path):
            raise ValueError("暂记位置已占用")
    if not git("check-ignore", "--no-index", "--", str(path)).strip():
        raise ValueError("无法确认暂记已从普通暂存排除")
    raw = (json.dumps(text, ensure_ascii=False) + "\n").encode()
    note.update(size=len(raw), writing=True)
    data["cards"][name] = dict(temporary=True, unverified=True, goal="临时便笺",
                               refs={}, uses=[], note=note, scene=here)
    flush(data)
    try:
        replace_local(path, raw)
        note.pop("writing")
        note["stamp"] = stamp(path)
        flush(data)
    except (ValueError, OSError) as exc:
        raise ValueError("暂记未写完，已暂停读取。核对状态后在原编号重写或清除") from exc


def discard(note: dict) -> None:
    """不打开正文。中断后仍可按原编号完成移除。"""
    path = checked(note)
    if existing(path):
        path.unlink()
    else:
        print("正文此前已缺失，仅移除本地定位。")
