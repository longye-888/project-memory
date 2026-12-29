"""固定入口、两个项目和内容核验。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import tempfile
import zipfile

from managed_entry import Lab, MANAGED, PYTHON, ROOT, SCRIPTS, fixture, options, sha, snapshot


def git_permissions(lab: Lab) -> None:
    """只保留精确的目录许可，不引入另一工作树或通配范围。"""
    rel = Path("plugin") / SCRIPTS / "git_scope.py"
    assert (ROOT / rel).read_bytes() == (MANAGED / rel).read_bytes()
    if os.name != "nt":
        return
    code = """import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from git_scope import git_scope
root = Path.cwd()
other = sys.argv[2]
def check(values, expected):
    os.environ['GIT_CONFIG_COUNT'] = str(len(values))
    for n, v in enumerate(values):
        os.environ[f'GIT_CONFIG_KEY_{n}'] = 'safe.directory'
        os.environ[f'GIT_CONFIG_VALUE_{n}'] = str(v)
    assert git_scope() == expected
check([other, '*', root.as_posix() + '/*'], [])
check([root, ''], [])
check([root, other, '*'], ['-c', 'safe.directory=' + root.as_posix()])
os.environ['GIT_CONFIG_KEY_0'] = 'core.worktree'
assert not git_scope()
"""
    lab.run(lab.a, *PYTHON, "-I", "-c", code, lab.scripts, lab.b)
    for work in (lab.a, lab.b):
        env = dict(lab.env, GIT_CONFIG_COUNT="3", GIT_CONFIG_KEY_0="safe.directory",
                   GIT_CONFIG_VALUE_0=str(work), GIT_CONFIG_KEY_1="safe.directory",
                   GIT_CONFIG_VALUE_1=str(work) + "/*", GIT_CONFIG_KEY_2="core.worktree",
                   GIT_CONFIG_VALUE_2=str(lab.b if work == lab.a else lab.a))
        assert lab.run(work, *PYTHON, lab.entry, "resume", "pulse", "--evidence", env=env) == lab.resume(work, "pulse")
        check = lab.run(work, *PYTHON, "-I", MANAGED / "pm.py", "--json", "status", env=env)
        assert json.loads(check) == lab.admin(work, "status")
    print("Git 目录许可通过 · 精确工作树、通配、重置及其他配置隔离", flush=True)


def host(lab: Lab) -> None:
    a, b = lab.a, lab.b
    assert not lab.start(a) and not lab.start(lab.root)
    assert lab.admin(a, "status")["state"] == "未固定"
    assert "未固定" in lab.hand(a, "status", fail=True)
    first = lab.admin(a, "pin", lab.old)
    lab.refused(b, "pin", lab.old, "--approved", first["plan"])
    lab.refused(a, "pin", lab.current, "--approved", first["plan"])
    for work, value in ((a, "ALPHA"), (b, "BETA")):
        assert lab.change(work, "pin", lab.old)["state"] == "无记录"
        assert not lab.start(work)
        lab.enable(work)
        lab.save(work, "pulse", value)
        assert value in lab.resume(work, "pulse")
    if os.name == "nt":
        # Windows 的配置路径可能只改变盘符或目录名的大小写。
        alias = Path(str(b)[0].swapcase() + str(b)[1:]).with_name("Desk")
        if alias.exists() and alias.samefile(b):
            assert lab.admin(alias, "status") == lab.admin(b, "status")
            assert lab.start(alias) == lab.start(b) and lab.old in lab.start(alias)
            assert lab.resume(alias, "pulse") == lab.resume(b, "pulse")
    lab.refused(a, "rollback")
    copied = lab.root / "copy"
    shutil.copytree(a, copied)
    other = lab.root / "checkout"
    lab.run(a, "git", "worktree", "add", "-q", "--detach", str(other))
    for isolated in (copied, other):
        assert lab.admin(isolated, "status")["state"] == "未固定"
        assert not lab.start(isolated) and "未固定" in lab.hand(isolated, "status", fail=True)
    lab.refused(copied, "pin", lab.old)
    assert not lab.start(lab.root) and not lab.start(a, cwd=str(b))
    assert not lab.start(a, agent_type="worker") and not lab.start(a, agent_id="123")
    assert not lab.start(a, "other") and not lab.start(a, hook_event_name="Stop")
    before_b = snapshot(b / ".project-memory")
    result = lab.change(a, "upgrade", lab.current)
    assert result["state"] == "可读" and result["previous"] == lab.old
    assert before_b == snapshot(b / ".project-memory")
    with ThreadPoolExecutor(max_workers=2) as pool:
        at_a, at_b = pool.map(lambda p: lab.resume(p, "pulse"), (a / "src", b))
    assert "HANDOFF_ALPHA" in at_a and "HANDOFF_BETA" not in at_a
    assert "HANDOFF_BETA" in at_b and "HANDOFF_ALPHA" not in at_b
    lab.save(b, "pulse", "BETA2")
    assert "HANDOFF_BETA2" in lab.resume(b, "pulse")
    git_permissions(lab)
    for work, version in ((a, lab.current), (b, lab.old)):
        trigger = lab.start(work)
        assert trigger.startswith("Project Memory " + version + "。")
        assert trigger == lab.start(work / "src") and lab.admin(work / "src", "status")["current"] == version
        for event in ("resume", "clear", "fork", "compact"):
            assert version in lab.start(work, event)
        guide = lab.registry / "versions" / version / "plugin" / SCRIPTS.parent / "SKILL.md"
        assert lab.hand(work, "--guide") == guide.read_text("utf8").strip()
        data = snapshot(work / ".project-memory")
        doctor = lab.run(work / "src", *PYTHON, lab.scripts / "doctor.py", "--probe-resume", "pulse")
        assert "本次试读命中" in doctor and "技能与启动钩子" in doctor
        assert version in doctor and "HANDOFF_" not in doctor
        assert data == snapshot(work / ".project-memory")
        print("清单与脚本试读", version, next(s for s in doctor.splitlines() if "信任状态" in s))
    for command in ("onboard", "recall"):
        assert lab.run(a, *PYTHON, lab.scripts / (command + ".py"), "--help")
    lab.frozen()
    print("A F 通过 · 双项目读写、来源隔离、真实安装清单、调用安装命令模拟五种启动事件和恢复", flush=True)


def integrity(lab: Lab) -> None:
    a, b = lab.a, lab.b
    versions = lab.registry / "versions"
    before = snapshot(versions)
    assert lab.stage(*lab.second)["version"] == lab.current
    lab.refused(a, "stage", lab.second[0], "--sha256", "0" * 64)
    other = lab.root / "other.zip"
    shutil.copyfile(lab.second[0], other)
    with zipfile.ZipFile(other, "a") as archive:
        archive.comment = b"different build"
    assert "拒绝覆盖" in lab.refused(a, "stage", other, "--sha256", sha(other))
    for invalid in ("build/plugin/../../outside", "build/plugin/hooks/START.py",
                    "build/plugin/extra.txt", "sibling/ignored"):
        package, digest = fixture(lab.root / "bad.zip", False, invalid)
        lab.refused(a, "stage", package, "--sha256", digest)
    assert not (lab.root / "outside").exists() and before == snapshot(versions)
    lab.refused(a, "upgrade", "../other")
    target = versions / lab.current / "plugin"
    proposal = lab.admin(b, "upgrade", lab.current)
    marker = a / "unexpected"
    for path in (target / SCRIPTS / "handoff.py", target / "hooks/start.py"):
        original = path.read_bytes()
        path.write_bytes(b"from pathlib import Path\nPath('unexpected').touch()\n")
        assert not lab.start(a) and "停止加载" in lab.hand(a, "status", fail=True)
        lab.refused(a, "status")
        lab.refused(b, "upgrade", lab.current, "--approved", proposal["plan"])
        assert not marker.exists() and lab.old in lab.start(b)
        path.write_bytes(original)
    assert before == snapshot(versions)
    skill = lab.scripts.parent / "SKILL.md"
    original = skill.read_bytes()
    skill.write_bytes(original + b"\n")
    assert not lab.start(a) and "不符" in lab.hand(b, "status", fail=True)
    lab.refused(a, "upgrade", lab.old)
    skill.write_bytes(original)
    pins = lab.registry / "projects"
    pin = pins / (lab.admin(a, "status")["project"] + ".json")
    raw = pin.read_bytes()
    foreign = pins / (lab.admin(b, "status")["project"] + ".json")
    pin.write_bytes(foreign.read_bytes())
    assert not lab.start(a)
    lab.refused(a, "status")
    data = json.loads(raw)
    data["current"]["version"] = str(lab.root)
    pin.write_text(json.dumps(data), encoding="utf8")
    assert not lab.start(a)
    lab.refused(a, "status")
    pin.write_bytes(raw)
    assert "HANDOFF_ALPHA" in lab.resume(a, "pulse")
    lab.frozen()
    print("B 通过 · 包校验、同号覆盖、异常路径、入口与引擎变动、选择记录错配", flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="pm-host-") as temp:
        session = Lab(Path(temp).resolve(), options())
        host(session)
        integrity(session)
