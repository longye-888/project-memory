"""在独立 Codex 配置中管理每个工作树使用的 Project Memory。"""

from __future__ import annotations

import argparse
from dataclasses import asdict
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile


sys.dont_write_bytecode = True
BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE / "plugin/skills/project-memory/scripts"))
from bindings import Choice, Project, gateway_id, installed_gateway
from bundles import Blocked, Engine, SCRIPTS, encode, home, installed, plain, read, record, require, sha, stage


def memory(root: Path) -> tuple[str, int | None, bool]:
    """覆盖交接及两种索引。独立便笺仅核对文件身份，不读正文。"""
    store = root / ".project-memory"
    legacy = root / "PROJECT_MEMORY.md"
    state = store / "state.json"
    local_index = store / "PROJECT_MEMORY.md"
    require(not os.path.lexists(store / "write.lock"), "项目正在写入或留有未决写锁")
    parts = {}
    notes = {}
    if os.path.lexists(store):
        plain(store, directory=True)
        for path in store.iterdir():
            plain(path)
            name = path.name
            if re.fullmatch(r"note-[a-f0-9]{32}\.json", name):
                info = path.stat()
                notes[name] = [info.st_ino, info.st_size, info.st_mtime_ns]
                require(len(notes) <= 6, "暂记目录待复核")
            else:
                require(name in {"state.json", "PROJECT_MEMORY.md", ".gitignore"},
                        "存在不明或未完成的本地写入，停止切换")
                parts[name] = read(path, 65536)
    has_legacy = os.path.lexists(legacy)
    if has_legacy:
        require(not os.path.lexists(local_index), "发现两份索引，先核实原件")
        parts["legacy"] = read(legacy, 8192)
    fmt = None
    referenced = {}
    if state.name in parts:
        data = record(parts[state.name])
        fmt = data["format"]
        require(type(fmt) is int and fmt > 0, "记录格式无效")
        cards = data["cards"]
        require(isinstance(cards, dict) and len(cards) <= 6 and len(data["retired"]) <= 1
                and len(data["reviews"]) <= 8, "记录数量异常")
        for line in (*cards.values(), *data["retired"].values()):
            require(isinstance(line, dict) and isinstance(line.get("scene"), dict)
                    and isinstance(line.get("refs"), dict) and isinstance(line.get("uses"), list),
                    "交接结构无效")
            if "note" in line:
                note = line["note"]
                require(not note.get("writing"), "存在未完成的便笺写入")
                referenced["note-" + note["slot"] + ".json"] = note["stamp"]
    require(referenced == notes, "暂记定位或文件身份不匹配")
    payload = {k: sha(v) for k, v in parts.items()}
    return sha(encode([payload, notes])), fmt, has_legacy or "PROJECT_MEMORY.md" in parts


def preflight(project: Project, engine: Engine) -> tuple[dict, str]:
    """目标版本对现状的读取结果优先于版本号顺序。"""
    engine.verify()
    snapshot, fmt, has_index = memory(project.root)
    trial = subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", str(BASE / "probe.py"), str(engine.folder / SCRIPTS)],
        cwd=project.root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=30,
    )
    if trial.returncode:
        label = f"格式 {fmt}" if fmt is not None else "本地记录"
        raise Blocked(f"{engine.version} 无法确认兼容性（{label}）。检查工作树、索引、记录和变更范围。"
                      "保留当前版本和最新数据，不自动降级。")
    report = record(trial.stdout)
    counts = ("format", "records", "index", "review", "recheck", "history")
    require(set(report) == {"revision", "enabled", *counts}
            and re.fullmatch("[0-9a-f]{20}", report["revision"]) and type(report["enabled"]) is bool
            and all(type(report[k]) is int and report[k] >= 0
                    for k in counts), "目标版本回执无效")
    require(fmt is None or report["format"] == fmt, "目标版本识别的记录格式不同")
    require(snapshot == memory(project.root)[0], "检查期间记忆变化，请重新预览")
    report["format"] = fmt
    mode = "索引" if has_index else "无记录"
    if fmt is not None:
        if not report["enabled"]:
            mode = "已停用"
        elif report["review"] or report["recheck"]:
            mode = "含待核项"
        elif report["records"] or report["history"]:
            mode = "可读"
    report["state"] = mode
    return report, snapshot


def target_for(action: str, old: Choice | None, version: str | None) -> Engine:
    if action == "rollback":
        if old is None or old.previous is None:
            raise Blocked("没有已固定的上一版")
        return old.previous
    if action == "pin":
        require(old is None, "已固定版本，请用 upgrade 预览切换")
    else:
        if old is None:
            raise Blocked("尚未固定版本，请先 pin")
        require(version != old.current.version, "已经使用这个版本")
    if not version:
        raise Blocked("缺少目标版本")
    return installed(version)


def inspect_choice(project: Project, action: str, version: str | None) -> dict:
    old = project.choice()
    gateway = gateway_id()
    if old:
        require(old.gateway == gateway, "固定入口内容发生变化，先由负责人核对")
        if action != "rollback":
            old.current.verify()
    if action == "status" and not old:
        return {"state": "未固定", "project": project.identity}
    engine = old.current if action == "status" and old else target_for(action, old, version)
    report, snapshot = preflight(project, engine)
    result = {
        "project": project.identity, "root": str(project.root),
        "current": old.current.version if old else None,
        "previous": old.previous.version if old and old.previous else None,
        "target": engine.version, "gateway": gateway, "digest": engine.digest, "archive": engine.archive,
        "entry": str(installed_gateway() / SCRIPTS / "handoff.py"), **report,
    }
    if action != "status":
        identity = [str(home()), project.identity, gateway, asdict(old) if old else None, action,
                    asdict(engine), snapshot, report]
        result["plan"] = sha(encode(identity))[:32]
    return result


def change(project: Project, args: argparse.Namespace) -> dict:
    """确认时重做试读，持锁到选择记录替换完成。"""
    report = inspect_choice(project, args.action, args.version)
    require(args.approved == report["plan"], "计划已变化，请重新预览")
    with project.lease(switching=True):
        old = project.choice()
        target = target_for(args.action, old, args.version)
        gateway = gateway_id()
        require(gateway == report["gateway"] and target.digest == report["digest"]
                and target.archive == report["archive"], "入口或目标版本内容已变化")

        def validate() -> None:
            require(report == inspect_choice(project, args.action, args.version), "当前计划已失效")
            target.verify()

        previous = old.current if old and args.action == "upgrade" else None
        project.commit(old, gateway, target, previous, validate)
        report.update(current=target.version, previous=previous.version if previous else None,
                      applied=True)
        report.pop("plan")
        return report


def show(result: dict) -> None:
    if "version" in result:
        print("已核验并导入", result["version"], "· 运行文件摘要", result["digest"])
        return
    print("工作树", result["project"][:12], "·", result["state"])
    if "target" not in result:
        return
    print("目录", result["root"])
    print("当前", result["current"] or "未固定", "· 上一版", result["previous"] or "无",
          "· 检查目标", result["target"])
    print("交接格式", result["format"] or "无", "· 活跃", result["records"], "· 历史", result["history"],
          "· 需核对", result["recheck"], "· 待复核", result["review"], "· 索引", result["index"])
    print("发布包摘要", result["archive"])
    print("运行文件摘要", result["digest"])
    print("固定交接入口", result["entry"])
    if "plan" in result:
        print("只读试取通过。新写入可能使上一版不再兼容。核实范围后才附加 --approved", result["plan"])
    elif result.get("applied"):
        print("工作树版本已切换，未覆盖项目数据。请新开会话。")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--json", action="store_true", help="仅输出适合程序读取的结果")
    p.set_defaults(version=None)
    modes = p.add_subparsers(dest="action", required=True)
    add = modes.add_parser("stage", help="导入已核验的发行 ZIP，不自动切换", allow_abbrev=False)
    add.add_argument("archive", type=Path)
    add.add_argument("--sha256", required=True, help="独立核实的发行附件 SHA-256")
    modes.add_parser("status", help="只读查看当前工作树的版本和数据兼容性")
    for action, description in (("pin", "首次固定"), ("upgrade", "改用指定版本"), ("rollback", "回到上一版")):
        child = modes.add_parser(action, help=description, allow_abbrev=False)
        if action != "rollback":
            child.add_argument("version")
        child.add_argument("--approved", metavar="计划号", help="仅在确认预览后传入")
    args = p.parse_args()
    if args.action == "stage":
        result = asdict(stage(args.archive, args.sha256))
    else:
        project = Project.here()
        if getattr(args, "approved", None) is not None:
            result = change(project, args)
        else:
            result = inspect_choice(project, args.action, args.version)
    if args.json:
        print(encode(result).decode())
    else:
        show(result)


if __name__ == "__main__":
    try:
        main()
    except Blocked as error:
        raise SystemExit(f"未切换 · {error}") from None
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError,
            subprocess.SubprocessError, zipfile.BadZipFile, RuntimeError):
        raise SystemExit("未完成。请核对发布包、入口、记录和工作树，保留原件。") from None
