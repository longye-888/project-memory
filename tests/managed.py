"""固定验收入口，覆盖切换中断和竞争。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import tempfile

from managed_compat import compatibility, privacy, rollback
from managed_entry import ADMIN, Lab, MANAGED, PYTHON, options, snapshot
from managed_host import host, integrity
from managed_init import initialization


BOOT = """import sys
sys.path.insert(0, sys.argv.pop(1))
import pm
"""
FAIL = BOOT + """
from unittest.mock import patch
with patch('os.replace', side_effect=OSError('interrupt')) as replace:
    try:
        pm.main()
    except OSError as e:
        assert e.args == ('interrupt',) and replace.call_count == 1
        print('stopped before replace')
    else:
        raise AssertionError()
"""
BUSY = BOOT + """
with pm.Project.here().lease():
    print('busy', flush=True)
    sys.stdin.readline()
"""


def transactions(lab: Lab) -> None:
    a = lab.a
    projects = lab.registry / "projects"
    lab.change(a, "pin", lab.old)
    lab.enable(a)
    lab.save(a, "tick", "ONE")
    change = ("upgrade", lab.current)
    preview = lab.admin(a, *change)["plan"]
    lab.save(a, "tick", "TWO")
    assert "计划" in lab.refused(a, *change, "--approved", preview)
    plan = lab.admin(a, *change)["plan"]
    confirm = (*change, "--approved", plan)
    lab.run(a, "git", "switch", "-qc", "review")
    assert lab.admin(a, *change)["recheck"] == 1
    lab.refused(a, *confirm)
    lab.run(a, "git", "switch", "-q", "main")
    lock = a / ".project-memory/write.lock"
    lock.touch()
    assert "写" in lab.refused(a, *confirm)
    lock.unlink()
    assert lab.admin(a, *change)["plan"] == plan
    data = snapshot(a / ".project-memory")
    original = snapshot(projects)
    with subprocess.Popen(
            [*PYTHON, "-I", "-c", BUSY, str(MANAGED)], cwd=a, env=lab.env, encoding="utf8",
            stdin=subprocess.PIPE, stdout=subprocess.PIPE) as holder:
        assert holder.stdout and holder.stdin
        try:
            assert holder.stdout.readline().strip() == "busy"
            assert "正在使用" in lab.run(a, *ADMIN, *confirm, fail=True)
        finally:
            holder.stdin.close()
            holder.wait(timeout=10)
    assert snapshot(projects) == original and snapshot(a / ".project-memory") == data
    assert "stopped before replace" in lab.run(a, *PYTHON, "-I", "-c", FAIL, str(MANAGED), *confirm)
    assert snapshot(projects) == original and snapshot(a / ".project-memory") == data
    assert "HANDOFF_TWO" in lab.resume(a, "tick")
    assert lab.admin(a, "status")["current"] == lab.old

    def apply() -> subprocess.CompletedProcess:
        return subprocess.run([*ADMIN, *confirm], cwd=a, env=lab.env, encoding="utf8",
                              capture_output=True, timeout=40)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(apply), pool.submit(apply)
        results = (first.result(), second.result())
    winner, = [p for p in results if not p.returncode]
    loser, = [p for p in results if p.returncode]
    assert json.loads(winner.stdout)["applied"] and "未切换" in loser.stderr
    assert lab.admin(a, "status")["current"] == lab.current
    assert snapshot(a / ".project-memory") == data
    lab.change(a, "rollback")
    assert "计划" in lab.refused(a, *confirm)
    assert "HANDOFF_TWO" in lab.resume(a, "tick")
    assert snapshot(a / ".project-memory") == data
    lab.frozen()
    print("D 通过 · 写入与分支变动、写锁、在用入口、提交前中断、并发只成功一次、往返后旧票失效", flush=True)


def run() -> None:
    args = options()
    for tests in ((initialization,), (transactions,), (host, integrity), (compatibility, rollback, privacy)):
        with tempfile.TemporaryDirectory(prefix="pm-life-") as temp:
            lab = Lab(Path(temp).resolve(), args)
            for test in tests:
                test(lab)
    print("PASS · 本次未授权钩子、未请求模型、未连接日常配置")


if __name__ == "__main__":
    run()
