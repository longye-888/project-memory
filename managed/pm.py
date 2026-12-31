"""在当前 Codex 配置中管理每个工作树使用的 Project Memory。"""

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
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "plugin/skills/project-memory/scripts"))
from bindings import Choice, Project, gateway_id, installed_gateway
from bridge import environment, launch
from bundles import Blocked, Engine, SCRIPTS, encode, home, installed, plain, read, record, require, sha, stage
from defaults import recommend, recommended, setup
from directory_id import directory_ids


ENTRY_CHANGE = ("1c7136d5f7c06f96a5591609a726a586b39a6394d5b31a29460f7547a048a78b",
                "4c47b95223510f72c970cb4e661b116d24cdd6f5aad0ab8ed89bd93ecadd3e3e")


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
    if action == "adopt-entry":
        if not old:
            raise Blocked("未找到原绑定，禁止通过入口迁移新建绑定")
        return old.current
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
        if action == "adopt-entry":
            require((old.gateway, gateway) == ENTRY_CHANGE, "入口迁移未获支持，请核对两个版本的完整性")
        else:
            require(old.gateway == gateway, "固定入口内容发生变化，先由负责人核对，不要重新绑定")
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
        if action == "adopt-entry" and old is not None:
            result.update(action=action, original_gateway=old.gateway)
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
        if old and args.action == "adopt-entry":
            previous = old.previous
        project.commit(old, gateway, target, previous, validate)
        report.update(current=target.version, previous=previous.version if previous else None,
                      applied=True)
        report.pop("plan")
        return report


def scope_command(project: Project, engine: Engine, docs: list[str], approval: str | None = None) -> str:
    """启用范围始终由实际选中的引擎校验。"""
    engine.verify()
    action = ["enable", "--approved", approval] if approval else ["plan"]
    script = engine.folder / SCRIPTS / "handoff.py"
    result = subprocess.run(
        [*launch(engine, script), *action, *("--docs=" + name for name in docs)],
        cwd=project.root, env=environment(engine), stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30,
    )
    require(result.returncode == 0, "目录范围或工作树已变化，请核对已有子目录并重新预览")
    return result.stdout.decode().strip()


def initial_plan(project: Project, docs: list[str]) -> tuple[dict, Engine, str]:
    old = project.choice()
    has_memory = any(os.path.lexists(project.root / path) for path in (
        "PROJECT_MEMORY.md", ".project-memory/PROJECT_MEMORY.md", ".project-memory/state.json"))
    require(old or not has_memory, "已有记忆但缺少版本绑定，请先核对原版本并迁移，未自动启用")
    engine = old.current if old else recommended()
    preview = inspect_choice(project, "status" if old else "pin", engine.version)
    require(preview["digest"] == engine.digest and preview["archive"] == engine.archive,
            "目标版本已变化，请重新预览")
    result = dict(action="init", project=project.identity, root=str(project.root),
                  target=engine.version, current=preview["current"], state=preview["state"])
    if has_memory or preview["format"] is not None or preview["index"]:
        require(old is not None, "已有记忆，未自动绑定")
        return dict(result, unchanged=True, enabled=preview["enabled"]), engine, ""
    require(all(Path(name).parts and not Path(name).is_absolute() for name in docs),
            "文档授权仅限项目内已有子目录")
    text = scope_command(project, engine, docs)
    token = text.rsplit(maxsplit=1)[-1] if text else ""
    require(re.fullmatch("[0-9a-f]{20}", token), "无法核实引擎的范围计划")
    folders = []
    for name in docs:
        folder = project.root / name
        plain(folder, directory=True)
        folders.append([name, *directory_ids(folder)[0]])
    identity = ["init-v1", str(home()), preview, old.serial if old else None, folders, token]
    return dict(result, docs=docs, plan=sha(encode(identity))[:32]), engine, token


def initialize(project: Project, requested: list[str], approval: str | None) -> dict:
    """一次确认绑定工作树、引擎和完整授权范围。"""
    docs = sorted(set(requested))
    plan, engine, token = initial_plan(project, docs)
    if approval is None:
        return plan
    require(approval == plan.get("plan"), "计划或项目已变化，未启用，请重新预览")

    def validate() -> None:
        require(Project.here() == project and initial_plan(project, docs)[0] == plan,
                "初始化计划已失效，请重新预览")

    with project.lease(switching=True):
        created = plan["current"] is None
        if created:
            project.commit(None, gateway_id(), engine, None, validate)
        else:
            validate()
        selected = project.choice()
        require(selected and selected.current == engine and selected.gateway == gateway_id(),
                "工作树绑定已变化，未启用")
        state = project.root / ".project-memory/state.json"
        try:
            scope_command(project, engine, docs, token)
            data = record(read(state, 65536))
            require(data.get("enabled") is True and data.get("docs") == docs, "未确认启用结果，请核对现状")
        except BaseException:
            # 仅撤回本次新建、未写入状态且未被替换的绑定。
            if (created and not os.path.lexists(state) and not os.path.lexists(state.parent / "write.lock")
                    and project.choice() == selected):
                project.pin.unlink()
            raise
        plan.pop("plan")
        return dict(plan, current=engine.version, applied=True, enabled=True, state="已启用")


def show(result: dict) -> None:
    if "recommended" in result:
        if "skill" in result:
            print("首次启用技能", result["skill"])
        print("新项目推荐版", result["recommended"], "· 已有绑定不变")
        if "plan" in result:
            print("尚未更改。管理员核对后附加 --approved", result["plan"])
        return
    if result.get("action") == "init":
        print("项目", result["root"])
        if result.get("unchanged"):
            status = "已启用" if result["enabled"] else result["state"]
            print("已保留原版本", result["current"], "·", status, "· 未改变启用状态或维护范围")
            return
        print("本机引擎", result["target"], "· 已启用" if result.get("applied") else "· 预览，无写入")
        print("本地 .project-memory/ 保存交接、索引、复核与权限，普通 Git 暂存忽略。")
        if result["docs"]:
            print("允许维护以下目录及子目录内已跟踪且干净的 md/rst/txt 说明，排除工作指令文件", result["docs"])
        else:
            print("仅本地记忆。不修改项目文档。")
        print("不授权改代码、自动提交或发布。")
        if "plan" in result:
            print("仅在负责人确认上述维护范围后附加 --approved", result["plan"])
        return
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
    if result.get("action") == "adopt-entry":
        print("仅迁移已核验的固定入口 1.12.3 → 1.12.5，保留引擎、回退点和记忆。")
        if "plan" in result:
            print("核对钩子和岗位权限后才附加 --approved", result["plan"])
        else:
            print("已迁移。请新开会话。")
        return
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
    modes.add_parser("setup", help="为当前配置登记首次启用技能，不改启动钩子", allow_abbrev=False)
    pref = modes.add_parser("recommend", help="查看或指定新项目的本机推荐版", allow_abbrev=False)
    pref.add_argument("version", nargs="?")
    pref.add_argument("--approved", metavar="计划号")
    init = modes.add_parser("init", help="首次启用，只确认记忆维护范围", allow_abbrev=False)
    init.add_argument("--docs", action="append", default=[], metavar="DIR")
    init.add_argument("--approved", metavar="计划号")
    modes.add_parser("status", help="只读查看当前工作树的版本和数据兼容性")
    adopt = modes.add_parser("adopt-entry", help="预览并确认旧工作树的固定入口迁移", allow_abbrev=False)
    adopt.add_argument("--approved", metavar="计划号")
    for action, description in (("pin", "首次固定"), ("upgrade", "改用指定版本"), ("rollback", "回到上一版")):
        child = modes.add_parser(action, help=description, allow_abbrev=False)
        if action != "rollback":
            child.add_argument("version")
        child.add_argument("--approved", metavar="计划号", help="仅在确认预览后传入")
    args = p.parse_args()
    if args.action == "stage":
        result = asdict(stage(args.archive, args.sha256))
    elif args.action == "setup":
        result = setup(BASE)
    elif args.action == "recommend":
        result = recommend(args.version, args.approved)
    elif args.action == "init":
        result = initialize(Project.here(), args.docs, args.approved)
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
