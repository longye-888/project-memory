"""只在独立配置中验证首次启用和推荐版。"""

from __future__ import annotations

import json
from pathlib import Path

from managed_entry import ADMIN, Lab, MANAGED, PYTHON, snapshot


FAIL_ENABLE = """import sys
from unittest.mock import patch
sys.path.insert(0, sys.argv.pop(1))
import pm
run = pm.scope_command
def fail(project, engine, docs, approval=None):
    if approval:
        raise pm.Blocked("stop before enable")
    return run(project, engine, docs)
with patch.object(pm, "scope_command", fail):
    try:
        pm.main()
    except pm.Blocked as error:
        assert str(error) == "stop before enable"
        print("stopped")
    else:
        raise AssertionError()
"""


def initialization(lab: Lab) -> None:
    a, b = lab.a, lab.b
    projects = lab.registry / "projects"
    assert lab.admin(a, "recommend")["recommended"] == lab.current
    setup = lab.admin(a, "setup")
    folder = lab.home / "skills/project-memory-init"
    assert Path(setup["skill"]) == folder / "SKILL.md"
    assert lab.admin(b, "setup") == setup
    (folder / "SKILL.md").write_bytes(b"custom")
    lab.run(a, *ADMIN, "setup", fail=True)
    assert (folder / "SKILL.md").read_bytes() == b"custom"

    lab.change(b, "pin", lab.old)
    lab.enable(b)
    lab.save(b, "pulse", "EARLIER")
    previous = snapshot(b / ".project-memory")
    stored = snapshot(projects)
    current = lab.admin(b, "init", "--docs", "src")
    assert current["unchanged"] and current["current"] == lab.old and "plan" not in current
    assert previous == snapshot(b / ".project-memory") and stored == snapshot(projects)
    assert "HANDOFF_EARLIER" in lab.resume(b, "pulse")

    before = snapshot(a)
    check = lab.admin(a / "src", "init")
    assert check["target"] == lab.current and not check["current"] and not check["docs"]
    assert check == lab.admin(a, "init") and not lab.start(a)
    assert before == snapshot(a) and stored == snapshot(projects)
    token = check["plan"]
    receipt = lab.registry / "versions" / lab.current / "receipt.json"
    original = receipt.read_bytes()
    try:
        receipt.write_text(json.dumps(dict(json.loads(original), digest="0" * 64)), encoding="utf8")
        assert "正式版运行文件摘要不符" in lab.refused(a, "init")
        lab.refused(a, "init", "--approved", token)
        assert lab.admin(b, "init")["current"] == lab.old
    finally:
        receipt.write_bytes(original)
    lab.refused(a, "init", "--approved", "invalid")
    lab.refused(a, "init", "--docs", ".")
    lab.refused(a, "init", "--docs", "missing")
    lab.refused(a, "init", "--docs", "src", "--approved", token)
    lab.refused(b, "init", "--approved", token)
    lab.run(a, "git", "switch", "-qc", "other")
    lab.refused(a, "init", "--approved", token)
    lab.run(a, "git", "switch", "-q", "main")
    assert not (a / ".project-memory").exists() and snapshot(projects) == stored

    if lab.old == "1.12.2" and lab.current == "1.12.3":
        choice = lab.admin(b, "recommend", lab.old)
        assert lab.admin(a, "recommend")["recommended"] == lab.current
        lab.admin(b, "recommend", lab.old, "--approved", choice["plan"])
        assert lab.admin(a, "init")["target"] == lab.old
        lab.refused(a, "init", "--approved", token)
        change = lab.admin(a, "recommend", lab.current)
        lab.admin(a, "recommend", lab.current, "--approved", change["plan"])
        assert stored == snapshot(projects) and previous == snapshot(b / ".project-memory")
    else:
        lab.run(b, *ADMIN, "recommend", lab.old, fail=True)

    other = lab.repository("Other")
    missing = lab.admin(other, "init")["plan"]
    lab.refused(other, "init", "--approved", token)
    assert "stopped" in lab.run(other, *PYTHON, "-I", "-c", FAIL_ENABLE, MANAGED,
                                "init", "--approved", missing)
    assert lab.admin(other, "status")["state"] == "未固定" and not (other / ".project-memory").exists()
    (other / "PROJECT_MEMORY.md").write_bytes(b"# Project Memory\n")
    lab.refused(other, "init")
    assert (other / "PROJECT_MEMORY.md").read_bytes() == b"# Project Memory\n"

    preview = lab.admin(a, "init", "--docs", "src")
    ok = lab.admin(a, "init", "--docs", "src", "--approved", preview["plan"])
    assert ok["current"] == lab.current and ok["enabled"] and ok["applied"]
    data = json.loads((a / ".project-memory/state.json").read_bytes())
    assert data["enabled"] and data["docs"] == ["src"] and not data["cards"]
    assert lab.current in lab.start(a)
    lab.refused(a, "init", "--docs", "src", "--approved", preview["plan"])
    lab.hand(a, "disable")
    stopped = snapshot(a / ".project-memory")
    report = lab.admin(a, "init")
    assert report["unchanged"] and not report["enabled"] and not lab.start(a)
    assert stopped == snapshot(a / ".project-memory")
    assert lab.admin(b, "status")["current"] == lab.old and previous == snapshot(b / ".project-memory")

    pinned = lab.repository("Pinned")
    lab.change(pinned, "pin", lab.old)
    existing = snapshot(projects)
    plan = lab.admin(pinned, "init")
    assert plan["target"] == lab.old and not plan["docs"]
    assert lab.admin(pinned, "init", "--approved", plan["plan"])["enabled"]
    assert existing == snapshot(projects) and lab.old in lab.start(pinned)
    assert not lab.run(pinned, "git", "status", "--porcelain")
    lab.frozen()
    print("首次启用通过 · 只读预览、范围确认、计划失效、中断、保留旧绑定与停用状态", flush=True)
