"""用本地发布标签复现两代 Python 之间的双向接手。"""

from argparse import Namespace
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from zipfile import ZipFile

from managed_entry import ADMIN, Lab, ROOT, SCRIPTS, fixture, sha, snapshot


def versions():
    return [subprocess.check_output(["py", "-3.11", "-c", "import sys; print(sys.executable)"],
                                    text=True).strip(),
            subprocess.check_output(["python", "-c", "import sys; print(sys.executable)"],
                                    text=True).strip()]


def run(root):
    paths = versions()
    old = root / "previous.zip"
    subprocess.run(["git", "archive", "--format=zip", "--prefix=old/", "--output=" + str(old),
                    "1.12.4"], cwd=ROOT, check=True)
    with ZipFile(old) as src:
        src.extractall(root)
    current, stamp = fixture(root / "current.zip", False)
    lab = Lab(root, Namespace(old=(str(old), sha(old)), current=(str(current), stamp),
                              old_reads_9=True, cli=shutil.which("codex")))
    site = root / "site.zip"
    subprocess.run(["git", "archive", "--format=zip", "--prefix=site/", "--output=" + str(site),
                    "1.12.3"], cwd=ROOT, check=True)
    lab.stage(site, sha(site))
    prior = root / "old/managed"
    cache = lab.installed.parent / "1.12.3"
    shutil.copytree(prior / "plugin", cache)
    assert (ROOT / "plugin" / SCRIPTS / "directory_id.py").read_bytes() == (
        lab.scripts / "directory_id.py").read_bytes()
    admin = ADMIN[1:]
    previous = ["-I", "-B", "-X", "utf8", str(prior / "pm.py"), "--json"]
    pin_root = lab.registry / "projects"
    seen = []
    for i, p in enumerate((lab.a, lab.b)):
        creator, reader = paths[i], paths[1-i]
        assert lab.run(p, creator, "-c", "import sys; print(sys.version_info.minor)") == str(11+i)
        def run_as(exe, *cmd, fail=False, stdin=None):
            return lab.run(p, exe, *cmd, fail=fail, stdin=stdin)

        def original(*args):
            return json.loads(run_as(creator, *previous, *args))

        def original_hand(*args, fail=False):
            return run_as(creator, "-B", "-X", "utf8", cache / SCRIPTS / "handoff.py", *args, fail=fail)

        def inspect(exe, *args):
            return json.loads(run_as(exe, *admin, *args))

        setup = original("init", "--docs", "src")
        original("init", "--docs", "src", "--approved", setup["plan"])
        version = "1.12.3" if i == 0 else "1.12.4"
        if i == 0:
            previous_plan = original("upgrade", version)
            original("upgrade", version, "--approved", previous_plan["plan"])
        key = setup["project"]
        seen.append(key)
        base = original_hand("status").splitlines()[0].split()[-1]
        original_hand("save", "pulse", "--goal", "完成 48 组复核", "--done", "已读",
                      "--pending", "待比较", "--next", "核对", "--ref", "facts.txt:1", "--base", base)
        assert "48" in original_hand("resume", "pulse")
        original_state = snapshot(p / ".project-memory")
        original_pin = pin_root / (key + ".json")
        before = json.loads(original_pin.read_bytes())
        before_all = snapshot(pin_root)
        alternate = json.loads(run_as(reader, *previous, "status"))
        assert alternate["state"] == "未固定" and alternate["project"] != key
        run_as(reader, *admin, "pin", lab.old, fail=True)
        plan = inspect(reader, "adopt-entry")
        assert plan["project"] == key and plan["target"] == version
        assert plan == inspect(creator, "adopt-entry")
        run_as(reader, *admin, "adopt-entry", "--approved", "bad", fail=True)
        assert before_all == snapshot(pin_root)
        inspect(reader, "adopt-entry", "--approved", plan["plan"])
        after = json.loads(original_pin.read_bytes())
        assert after["gateway"] != before["gateway"] and set(before_all) == set(snapshot(pin_root))
        for field in ("project", "current", "previous"):
            assert after[field] == before[field]
        for exe in paths:
            assert inspect(exe, "status")["project"] == key
            answer = run_as(exe, "-B", "-X", "utf8", lab.entry, "resume", "pulse", "--evidence")
            assert "48" in answer
            incoming = json.dumps(dict(hook_event_name="SessionStart", source="startup", cwd=str(p)))
            start = lab.installed / "hooks/start.py"
            assert version in run_as(exe, "-I", "-B", "-X", "utf8", start, stdin=incoming)
        assert snapshot(p / ".project-memory") == original_state
        alternate_pin = pin_root / (alternate["project"] + ".json")
        assert not alternate_pin.exists()
        alternate_pin.write_text(json.dumps(dict(after, project=alternate["project"])), encoding="utf8")
        double = snapshot(pin_root)
        for exe in paths:
            assert "两套绑定" in run_as(exe, *admin, "status", fail=True)
            run_as(exe, "-B", "-X", "utf8", lab.entry, "resume", fail=True)
        assert snapshot(pin_root) == double
        alternate_pin.unlink()
        lab.change(p, "upgrade", lab.current)
        for exe in paths:
            assert "48" in run_as(exe, "-B", "-X", "utf8", lab.entry, "resume", "pulse")
            direct = ROOT / "plugin" / SCRIPTS / "handoff.py"
            assert "48" in run_as(exe, "-B", "-X", "utf8", direct, "resume", "pulse")
        assert snapshot(p / ".project-memory") == original_state
        base = run_as(reader, "-B", "-X", "utf8", lab.entry, "status").splitlines()[0].split()[-1]
        run_as(reader, "-B", "-X", "utf8", lab.entry, "save", "pulse", "--goal", "复核 57 组",
               "--done", "已读", "--pending", "待比较", "--next", "核对", "--ref", "facts.txt:1", "--base", base)
        assert "57" in run_as(creator, "-B", "-X", "utf8", lab.entry, "resume", "pulse")
        state = json.loads((p / ".project-memory/state.json").read_bytes())
        assert list(state["cards"]) == ["pulse"] and state["docs"] == ["src"]
        assert inspect(creator, "status")["project"] == key
        lab.change(p, "rollback")
        assert "57" in run_as(reader, "-B", "-X", "utf8", lab.entry, "resume", "pulse")
        print("PASS", i, "旧版复现、跨版本迁移、双绑定拒绝、启动、更新与回退", flush=True)
    before = snapshot(pin_root)
    copy = root / "copy"
    shutil.copytree(lab.a, copy)
    linked = root / "linked"
    lab.run(lab.a, "git", "worktree", "add", "--detach", linked)
    for exe in paths:
        for target in (copy, linked):
            assert json.loads(lab.run(target, exe, *admin, "status"))["state"] == "未固定"
            lab.run(target, exe, "-B", "-X", "utf8", lab.entry, "resume", fail=True)
        lab.run(copy, exe, *admin, "pin", lab.current, fail=True)
        lab.run(copy, exe, *admin, "adopt-entry", fail=True)
        lab.run(copy, exe, *admin, "init", fail=True)
    assert before == snapshot(pin_root) and len(list(pin_root.glob("*.json"))) == len(set(seen)) == 2
    print("PASS 副本和关联工作树拒绝继承，原绑定各一份", flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="win-id-") as temp:
        run(Path(temp).resolve())
