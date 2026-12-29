"""在隔离的 Python 进程中调用已核验版本，只返回状态摘要。"""

from __future__ import annotations

import importlib
import json
import os
import re
import stat
import subprocess
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent / "plugin/skills/project-memory/scripts"))
from bindings import load_scripts
from git_scope import git_scope


def read_only(event: str, args: tuple) -> None:
    """拒绝试读程序意外落盘或打开便笺。发行包仍须预先审核。"""
    if event == "open":
        name, _, flags = args
        if isinstance(name, int) and stat.S_ISFIFO(os.fstat(name).st_mode):
            return
        if (isinstance(name, (str, bytes)) and Path(os.fsdecode(name)).name.lower().startswith("note-")
                or flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)):
            raise PermissionError()
    if event in {"os.rename", "os.remove", "os.mkdir", "os.rmdir", "os.chmod", "os.link",
                 "os.symlink", "os.utime", "os.truncate", "os.system", "socket.connect"}:
        raise PermissionError()
    if event == "subprocess.Popen":
        program, command, _, _ = args
        prefix = ["git", "-c", "core.fsmonitor=false", *git_scope()]
        if isinstance(command, str):
            start = subprocess.list2cmdline(prefix) + " "
            action = command[len(start):].split(" ", 1)[0] if command.startswith(start) else ""
        else:
            action = command[len(prefix)] if command[:len(prefix)] == prefix else ""
        if program not in (None, "git") or action not in {"status", "ls-files", "check-ignore", "rev-parse"}:
            raise PermissionError()


def check_cards(engine, data: dict) -> None:
    """校验接手所需字段，不读取工程原件。"""
    for item in data["reviews"].values():
        engine.short(item["reason"])
        if item["task"] != "*":
            engine.key(item["task"])
    for name, card in (*data["cards"].items(), *data["retired"].items()):
        engine.key(name)
        scene = card["scene"]
        if (not isinstance(scene["head"], str) or not isinstance(scene["branch"], str)
                or not isinstance(scene["overflow"], bool)
                or not re.fullmatch("[0-9a-f]{64}", scene["changes"])):
            raise ValueError()
        engine.short(card["goal"])
        for key in card["uses"]:
            engine.key(key)
        if card["refs"]:
            engine.check_ranges(card["refs"])
            if any(not re.fullmatch("[0-9a-f]{64}", v) for v in card["refs"].values()):
                raise ValueError()
        if not card.get("unverified") and not card.get("scope_only"):
            if not card["refs"]:
                raise ValueError()
            for key in ("done", "pending", "next"):
                engine.short(card[key])


def probe(scripts: Path) -> dict:
    sys.addaudithook(read_only)
    load_scripts(scripts)
    engine = importlib.import_module("handoff")
    if not engine.__file__ or Path(engine.__file__).resolve() != scripts / "handoff.py":
        raise ValueError()
    data = engine.state()
    check_cards(engine, data)
    here = engine.scene()
    anchors = engine.read_anchors()
    if here["overflow"]:
        raise ValueError()
    pending = 0
    for card in data["cards"].values():
        if (card["scene"] != here or any(card.get(k) for k in (
                "rule_pending", "conflict", "recheck", "unverified", "held", "record_only"))):
            pending += 1
    return {"revision": engine.version(data, here), "format": data["format"],
            "enabled": data["enabled"], "records": len(data["cards"]), "index": len(anchors),
            "history": len(data["retired"]) + len(data.get("closed", [])),
            "review": len(data["reviews"]), "recheck": pending}


if __name__ == "__main__":
    try:
        print(json.dumps(probe(Path(sys.argv[1]))))
    except Exception:
        # 兼容性检查不回显项目字段、原文或异常参数。
        raise SystemExit(1) from None
