"""兼容性取证只在临时项目上进行。"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import zipfile

from managed_entry import Lab, PYTHON, SECRET, options, sha, snapshot


def compatibility(lab: Lab) -> None:
    a, b = lab.a, lab.b
    for project in (a, b):
        lab.change(project, "pin", lab.old)
        lab.enable(project)
    assert lab.admin(a, "status")["state"] == "无记录"
    lab.save(a, "pulse", "INITIAL")
    lab.edit(a, "pin", "origin", "--cue", "calibration", "--ref", "facts.txt:1")
    preview = lab.admin(a, "upgrade", lab.current)
    assert preview["state"] == "可读" and preview["records"] == preview["index"] == 1
    lab.edit(a, "flag", "meter", "--task", "pulse", "--reason", "Please review")
    attention = lab.admin(a, "upgrade", lab.current)
    assert attention["state"] == "含待核项" and attention["review"] == 1
    lab.refused(a, "upgrade", lab.current, "--approved", preview["plan"])
    lab.edit(a, "resolve", "meter", "--ref", "facts.txt:1")
    lab.hand(b, "disable")
    assert lab.change(b, "upgrade", lab.current)["state"] == "已停用" and not lab.start(b)
    assert lab.change(b, "rollback")["state"] == "已停用" and not lab.start(b)
    data = a / ".project-memory"
    state = data / "state.json"
    index = data / "PROJECT_MEMORY.md"
    raw = state.read_bytes()
    saved = json.loads(raw)
    bad_card = json.loads(raw)
    del bad_card["cards"]["pulse"]["goal"]
    for bad in (b"{", b"null", json.dumps(bad_card).encode(),
                json.dumps(dict(saved, format=999)).encode(), json.dumps(dict(saved, binding="other")).encode()):
        state.write_bytes(bad)
        lab.refused(a, "upgrade", lab.current)
    state.write_bytes(raw)
    original = index.read_bytes()
    index.write_bytes(b"incorrect index")
    lab.refused(a, "upgrade", lab.current)
    index.write_bytes(original)
    legacy = a / index.name
    legacy.write_bytes(b"# Project Memory\n")
    lab.refused(a, "upgrade", lab.current)
    legacy.unlink()
    assert lab.admin(a, "status")["current"] == lab.old
    assert lab.admin(a, "status")["recheck"] == 1
    stale = lab.hand(a, "resume", "pulse", "--evidence", fail=True)
    assert "HANDOFF_INITIAL" in stale and "待复核" in stale
    lab.save(a, "pulse", "VERIFIED")
    assert "HANDOFF_VERIFIED" in lab.resume(a, "pulse")
    print("C 通过 · 记录、索引、停用、待核、损坏和身份不符", flush=True)


def rollback(lab: Lab) -> None:
    a = lab.a
    data = a / ".project-memory"
    state = data / "state.json"
    lab.save(a, "archive", "REMOVE_ME")
    lab.save(a, "cancel", "STOP")
    lab.change(a, "upgrade", lab.current)
    before = lab.admin(a, "rollback")
    lab.save(a, "pulse", "CORRECTED")
    lab.save(a, "new", "AFTER")
    lab.edit(a, "retire", "cancel", "--close", "verbal")
    check = lab.hand(a, "status", "archive").split("整项清除核对码 ")[1].split()[0]
    lab.edit(a, "retire", "archive", "--erase", "--erase-kind", "work", "--erase-check", check)
    assert json.loads(state.read_bytes())["format"] == 4
    lab.refused(a, "rollback", "--approved", before["plan"])
    current = snapshot(data)
    assert lab.change(a, "rollback")["current"] == lab.old
    assert current == snapshot(data)
    lab.refused(a, "rollback")
    after = json.loads(state.read_bytes())
    assert any("erased" in item for item in after["closed"])
    assert any(item.get("name") == "cancel" for item in after["closed"])
    assert "cancel" not in after["cards"] and "REMOVE_ME" not in state.read_text("utf8")
    assert "HANDOFF_AFTER" in lab.resume(a, "new")
    assert "HANDOFF_CORRECTED" in lab.resume(a, "pulse")
    assert "The limit is 8" in lab.run(a, *PYTHON, lab.scripts / "recall.py", "--action", "origin")
    assert lab.admin(a, "status")["index"] == 1 and lab.admin(a, "status")["history"] == 2
    print("E 兼容回退通过 · 格式 4 的新增、更正、撤销、遗忘和索引全部保留", flush=True)
    lab.change(a, "upgrade", lab.current)
    ticket = lab.admin(a, "rollback")["plan"]
    lab.edit(a, "save", "billing", "--rule", "Use limit 8", "--asked", "Use signed units")
    lab.edit(a, "save", "billing", "--reported", "Workshop used 11")
    assert lab.admin(a, "status")["format"] == 9
    reason = lab.refused(a, "rollback", "--approved", ticket)
    if lab.old_reads_9:
        assert "计划" in reason
        before = snapshot(data)
        assert lab.change(a, "rollback")["current"] == lab.old
        assert "Workshop used 11" in lab.hand(a, "resume", "billing", "--evidence", fail=True)
        assert lab.change(a, "upgrade", lab.current)["current"] == lab.current
        assert before == snapshot(data)
        print("E 格式 9 双向兼容通过 · 新增口述和待核状态保留", flush=True)
    else:
        assert "格式 9" in reason and "格式 9" in lab.refused(a, "rollback")
        lab.refused(a, "upgrade", lab.old)
        print("E 不兼容回退通过 · 格式 9 被旧版拒绝", flush=True)
    assert lab.admin(a, "status")["current"] == lab.current
    assert "Workshop used 11" in lab.hand(a, "resume", "billing", "--evidence", fail=True)
    assert "HANDOFF_AFTER" in lab.resume(a, "new")
    print("E 当前版本和最新记录仍可读", flush=True)


def privacy(lab: Lab) -> None:
    a = lab.a
    lab.edit(a, "save", "memo1", "--temporary", SECRET)
    state = a / ".project-memory"
    note, = state.glob("note-*.json")
    assert SECRET in note.read_text("utf8")
    assert lab.admin(a, "status")["current"] == lab.current
    assert SECRET not in lab.start(a)
    for version, fault in (
            ("0.2.1", "next(Path('.project-memory').glob('note-*.json')).read_bytes()"),
            ("0.2.2", "Path('unauthorized').touch()"),
            ("0.2.3", "Path('unauthorized').write_bytes(b'x')")):
        source = lab.root / (version + ".zip")
        with zipfile.ZipFile(lab.second[0]) as original, zipfile.ZipFile(source, "w") as dest:
            for item in original.infolist():
                body = original.read(item)
                if item.filename.endswith("/plugin/.codex-plugin/plugin.json"):
                    body = json.dumps(dict(json.loads(body), version=version)).encode()
                if item.filename.endswith("/scripts/handoff.py"):
                    body += ("\nfrom pathlib import Path\n" + fault + "\n").encode()
                dest.writestr(item.filename, body)
        assert lab.stage(source, sha(source))["version"] == version
        assert "无法确认兼容性" in lab.refused(a, "upgrade", version)
        assert not (a / "unauthorized").exists()
    parked = lab.root / "absent"
    note.rename(parked)
    assert "暂记定位" in lab.refused(a, "status")
    parked.rename(note)
    assert lab.admin(a, "status")["current"] == lab.current
    assert all(SECRET.encode() not in p.read_bytes() for p in (lab.registry / "projects").iterdir())
    lab.frozen()
    print("C 隐私通过 · 仅核对便笺身份，阻断试读正文、写文件和丢失便笺", flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="pm-compat-") as temp:
        session = Lab(Path(temp).resolve(), options())
        compatibility(session)
        rollback(session)
        privacy(session)
