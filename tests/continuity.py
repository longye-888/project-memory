"""无模型、无网络。用独立仓库复现交接、撤权和竞争写入。"""

import concurrent.futures
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def verify(scripts: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="pm-work-") as temp:
        run(Path(temp).resolve(), scripts)
    movement(scripts)
    rotation(scripts)
    print("PASS continuity")


def rotation(scripts: Path) -> None:
    """轮转不能恢复已撤回的旧批准。"""
    with tempfile.TemporaryDirectory(prefix="pm-rotate-") as temp:
        work = Path(temp).resolve()
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")

        def git(*args):
            return subprocess.check_output(["git", "-c", "user.name=Demo", "-c", "user.email=demo@example.invalid",
                                            *args], cwd=work, env=env).decode("utf8").strip()

        def recall(*args, code=0):
            r = subprocess.run([sys.executable, "-B", "-X", "utf8", str(scripts / "recall.py"), *args],
                               cwd=work, env=env, capture_output=True, encoding="utf8")
            assert r.returncode == code and "Traceback" not in r.stderr, (args, r.stdout, r.stderr)
            return r.stdout + r.stderr

        git("init", "-q", "-b", "main")
        policy = work / "policy.txt"
        policy.write_bytes(b"Loading bay approved.\n")
        git("add", "policy.txt")
        git("commit", "-qm", "gate")
        rev = git("rev-parse", "HEAD")
        index = f"# Project Memory\n- load | Loading bay | @source | {rev}:policy.txt:1-1\n"
        (work / "PROJECT_MEMORY.md").write_bytes(index.encode())
        assert "approved" in recall("--action", "load")
        ops = work / "ops"
        ops.mkdir()
        notice = ops / "handover.md"
        notice.write_bytes(b"Unrelated log\n" * 5000 + b"Loading bay withdrawn.\n")
        assert "approved" not in recall("--action", "load", code=1)
        gate = ops / "receipts.csv"
        gate.write_bytes(b"R7,hold\nR7-X,collision\n")
        git("add", "ops", "PROJECT_MEMORY.md")
        git("commit", "-qm", "hold")
        signing = git("rev-parse", "HEAD")
        notice.unlink()
        for period in range(15):
            gate.write_bytes(f"R7-{period},other\n".encode())
            changed = index.replace("- load |", f"- cycle-{period} |")
            (work / "PROJECT_MEMORY.md").write_bytes(changed.encode())
            git("add", "ops", "PROJECT_MEMORY.md")
            git("commit", "-qm", f"period {period}")
        assert signing in recall("--history", "load")
        (work / "PROJECT_MEMORY.md").write_bytes(index.encode())
        assert "approved" not in recall("--action", "load", code=1)
        assert "ops/handover.md" in recall("--recover", "load", code=1)
        result = recall("--events", "ops", "R7")
        assert f"{signing}:ops/receipts.csv:1" in result and result.count(":ops/") == 1
        assert "hold" not in result
        for mode in ("--action", "--recover"):
            hint = recall(mode, "load", code=1)
            assert signing[:12] in hint and "approved" not in hint and "withdrawn" not in hint
    print("PASS rolled evidence and withdrawn notice beyond 64 KiB")


def movement(scripts: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="pm-ref-") as temp:
        work = Path(temp).resolve()
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")

        def git(*args):
            subprocess.run(["git", "-c", "user.name=Demo", "-c", "user.email=demo@example.invalid", *args],
                           cwd=work, env=env, capture_output=True, check=True)

        def hand(*args, code=0):
            proc = subprocess.run([sys.executable, "-B", "-X", "utf8", str(scripts / "handoff.py"), *args],
                                  cwd=work, env=env, capture_output=True, encoding="utf8")
            assert proc.returncode == code and (not proc.stderr or (code == 1 and proc.stderr.startswith("暂停 · "))), (args, proc.stdout, proc.stderr)
            return proc.stdout + proc.stderr

        git("init", "-q", "-b", "main")
        git("config", "core.autocrlf", "true")
        route = work / "pages/[group]/[figure].svg.ts"
        other = work / "pages/g/f.svg.ts"
        for item, content in ((route, "renderChart()"), (other, "unrelated()")):
            item.parent.mkdir(parents=True)
            item.write_text(content + "\n", encoding="utf8")
        guide = work / "guide.md"
        guide.write_bytes(b"Intro\r\nCase A\r\nCase B\r\n")
        git("add", "guide.md", "pages")
        git("commit", "-qm", "first")
        hand("enable", "--approved", hand("plan").split()[-1])
        payload = ("--goal", "verify", "--done", "one", "--pending", "other", "--next", "OLD_ACTION")
        hand("save", "line", *payload, "--ref", "guide.md:2", "--ref", "guide.md:2-2",
             "--base", hand("status").split()[1])
        entry = json.loads((work / ".project-memory/state.json").read_bytes())["cards"]["line"]
        assert list(entry["refs"]) == ["guide.md:2-2"]
        assert "Case A" in hand("resume", "line", "--evidence")
        hand("save", "line", *payload, "--ref", "guide.md:2-3", "--base", hand("status").split()[1])
        data = work / ".project-memory/state.json"
        before = data.read_bytes()
        for n, (contents, hit) in enumerate([
            ("added\nIntro\nCase A\nCase B", "guide.md:3-4"),
            ("Case A\nCase B\nCase A\nCase B", ""),
            ("Case A\nCase B changed", ""),
            ("Case A\nCase B", "guide.md:1-2"),
        ]):
            guide.write_bytes(contents.encode())
            git("add", "guide.md")
            git("commit", "-qm", str(n))
            output = hand("resume", "--evidence", code=1)
            assert "OLD_ACTION" not in output and "Case A" not in output
            assert ("原文位置" in output) == bool(hit) and hit in output, output
            assert data.read_bytes() == before
        guide.write_bytes(b"Case A\nCase B\nnot committed\n")
        hand("save", "dirty", *payload, "--ref", "guide.md:1-2", "--base", hand("status").split()[1])
        guide.write_bytes(b"prefix\nCase A\nCase B\n")
        output = hand("resume", "dirty", "--evidence", code=1)
        assert "原文位置" not in output and "OLD_ACTION" not in output
        full = "".join(f"Line {n}\n" for n in range(1, 75))
        guide.write_bytes(full.encode())
        git("add", "guide.md")
        git("commit", "-qm", "evidence")
        refs = ("--ref", "guide.md:1-24", "--ref", "guide.md:25-48", "--ref", "guide.md:49-72")
        hand("save", "long", *payload, *refs, "--base", hand("status").split()[1])
        output = hand("resume", "long", "--evidence")
        assert "Line 24" in output and "Line 72" in output and "Line 73" not in output
        exact = data.read_bytes()
        for bad, message in [(("--ref", "guide.md:1-25"), "单段限 24 行"),
                             ((*refs, "--ref", "guide.md:73"), "合计限 72 行"),
                             (("--ref", "guide.md:70-76"), "文件共 74 行"),
                             ((*refs, "--hold", "guide.md:1-13"), "单段限 12 行")]:
            rejection = hand("save", "long", *payload, *bad, "--base", hand("status").split()[1], code=1)
            assert message in rejection
            assert data.read_bytes() == exact
        guide.write_bytes(("Moved\n" + full).encode())
        git("add", "guide.md")
        git("commit", "-qm", "move")
        moved = hand("resume", "long", "--evidence", code=1)
        assert "guide.md:2-25" in moved and "guide.md:50-73" in moved and "OLD_ACTION" not in moved
        def store(*args, code=0):
            return hand("save", "verbal", *args, "--base", hand("status").split()[1], code=code)

        receipt = store("--cue", "A room", "--boundary", "No replay", *payload)
        assert "仅保留待核回访" in receipt
        oral = data.read_bytes()
        saved = json.loads(oral)
        lead = saved["cards"]["verbal"]
        assert saved["format"] == 3 and "done" not in lead and "next" not in lead
        out = hand("resume", "verbal", "--evidence", code=1)
        assert "A room" in out and "No replay" in out and "OLD_ACTION" not in out
        store("--cue", "invalid", "--lift", "verbal", code=1)
        store("--ref", "guide.md:1", code=1)
        assert data.read_bytes() == oral
        store("--cue", "B room", "--boundary", "No replay", "--replaces", "Location corrected")
        assert b"A room" not in data.read_bytes()
        hand("save", "hold", "--cue", "case", "--boundary", "Review",
             "--base", hand("status").split()[1])
        hand("save", "hold", "--boundary", "Wait for owner", "--replaces", "Review",
             "--hold", "verbal", "--base", hand("status").split()[1])
        stopped = hand("resume", "hold", "--evidence", code=1)
        assert "交接标记暂停" in stopped and "Wait for owner" in stopped and "case" in stopped
        hand("retire", "hold", "--close", "verbal", "--base", hand("status").split()[1])
        store(*payload, "--ref", "guide.md:1")
        actual = data.read_bytes()
        assert json.loads(actual)["format"] == 2
        current = hand("resume", "verbal", "--evidence")
        assert "B room" in current and "No replay" in current
        store("--cue", "C room", "--clear-uses", code=1)
        assert data.read_bytes() == actual
        store("--cue", "C room")
        changed = json.loads(data.read_bytes())["cards"]["verbal"]
        expected = dict(json.loads(actual)["cards"]["verbal"], cue="C room", scope_only=True)
        del expected["next"]
        assert changed == expected and not changed.get("unverified")
        assert "No replay" in hand("resume", "verbal", "--evidence", code=1)
        timing = "初验据负责人确认未接电，复验已接电，通电时长无记录"
        store("--goal", "Power check", "--done", timing, "--pending", "Duration",
              "--next", "OLD_ACTION", "--ref", "guide.md:1")
        condition = "No replay. Owner requires signed acceptance."
        store("--boundary", condition)
        store("--cue", "D room")
        detail = hand("status", "verbal")
        assert timing in detail and "D room" in detail and "OLD_ACTION" not in detail
        after = hand("resume", "verbal", "--evidence", code=1)
        assert timing in after and condition in after and "OLD_ACTION" not in after
        store("--cue", "C room", "--boundary", "No replay", *payload, "--ref", "guide.md:1")
        assert condition not in hand("status", "verbal")
        actual = data.read_bytes()
        resumed = hand("resume", "verbal", "--evidence")
        assert "C room" in resumed and "No replay" in resumed and "B room" not in resumed
        store("--hold", "verbal")
        paused = json.loads(data.read_bytes())["cards"]["verbal"]
        original = json.loads(actual)["cards"]["verbal"]
        assert all(paused[k] == original[k] for k in ("refs", "scene", "done", "uses", "cue"))
        stopped = hand("resume", "verbal", "--evidence", code=1)
        assert "OLD_ACTION" not in stopped and "未查业务原件" in stopped
        assert "guide.md" not in stopped and "原文位置" not in stopped
        store("--lift", "verbal", code=1)
        assert "交接标记暂停" in hand("resume", "verbal", "--evidence", code=1)
        hand("save", "missing", "--cue", "ERASE_THIS", "--base", hand("status").split()[1])
        hand("retire", "missing", "--close", "verbal", "--base", hand("status").split()[1])
        assert b"ERASE_THIS" not in data.read_bytes()
        closed = hand("resume", "missing", "--evidence", code=1)
        assert "未保留主题" in closed and "ERASE_THIS" not in closed
        guide.unlink()
        assert "原文位置" not in hand("resume", "line", "--evidence", code=1)
        filename = route.relative_to(work).as_posix()
        hand("save", "chart", *payload, "--ref", filename + ":1", "--base", hand("status").split()[1])
        hand("pin", "chart", "--cue", "Chart route", "--ref", filename + ":1",
             "--base", hand("status").split()[1])
        out = hand("resume", "chart", "--evidence")
        assert "renderChart()" in out and "unrelated()" not in out
        recall = (sys.executable, "-B", "-X", "utf8", str(scripts / "recall.py"))
        for mode in ("--recover", "--action"):
            verified = subprocess.run([*recall, mode, "chart"], cwd=work, env=env,
                                      capture_output=True, text=True, encoding="utf8", check=True)
            assert "renderChart()" in verified.stdout and "unrelated()" not in verified.stdout
        for bad in ("pages/*/f.svg.ts", "pages/?/f.svg.ts", "pages/[group]/../../guide.md",
                    ":(glob)pages/g/f.svg.ts", ".git/config"):
            hand("save", "chart", *payload, "--ref", bad + ":1",
                 "--base", hand("status").split()[1], code=1)
        other.write_text("changed()\n", encoding="utf8")
        route.write_text("// note\nrenderChart()\n", encoding="utf8")
        git("add", "pages")
        git("commit", "-qm", "Move source")
        out = hand("resume", "chart", "--evidence", code=1)
        assert filename + ":2-2" in out and "changed()" not in out
        check = hand("status", "chart").split("整项清除核对码 ")[1].split()[0]
        hand("retire", "chart", "--erase", "--erase-kind", "work",
             "--erase-check", check, "--base", hand("status").split()[1])
        hand("unpin", "chart", "--base", hand("status").split()[1])
        git("checkout", "-qb", "followup")
        hand("save", "parcel", "--cue", "Check arrival", "--base", hand("status").split()[1])
        assert "--hold verbal" in hand("status")
        hand("save", "parcel", "--rule", "On confirmation", "--base", hand("status").split()[1])
        recorded_at = json.loads(data.read_bytes())["cards"]["parcel"]["rule_head"]
        assert "同批凭据" not in hand("resume", "parcel", "--evidence", code=1)
        for name in ("pages/到货.md", "pages/AGENTS.md", "pages/.private.md", "pages/tmp.py", "outside.md"):
            (work / name).write_bytes(b"NEW_CONTENT\n")
        git("add", "pages", "outside.md")
        git("commit", "-qm", "test: Add follow-up documents")

        def evidence():
            return hand("resume", "parcel", "--evidence", code=1)

        hand("save", "parcel", "--rule", "On confirmation", "--base", hand("status").split()[1])
        assert "到货.md" not in evidence()
        assert recorded_at[:12] in evidence() and "同批凭据" in evidence()
        plan = hand("plan", "--docs", "pages").split()[-1]
        hand("enable", "--docs", "pages", "--approved", plan)
        initial = data.read_bytes()
        notice = evidence()
        assert "pages/到货.md" in notice and "待核口述" in notice
        assert not any(n in notice for n in ("NEW_CONTENT", "AGENTS.md", ".private.md", "tmp.py", "outside.md"))
        assert "到货.md" not in hand("resume", "parcel", code=1)
        assert "到货.md" not in hand("status") and data.read_bytes() == initial
        hand("save", "sealed", "--cue", "One document", "--hold", "verbal", "--boundary", "Do not read",
             "--base", hand("status").split()[1])
        assert "到货.md" not in evidence()
        check = hand("status", "sealed").split("整项清除核对码 ")[1].split()[0]
        hand("retire", "sealed", "--erase", "--erase-kind", "hold",
             "--erase-check", check, "--base", hand("status").split()[1])
        assert "到货.md" not in evidence()
        hand("save", "parcel", "--rule", "Only if signed", "--base", hand("status").split()[1])
        assert "同批凭据" not in evidence()
    print("PASS document hints stay in scope and stop after restriction or erasure")
    print("PASS literal bracket paths, independent proofs and changed source locations")
    print("PASS locate exact, moved, duplicated, modified and unavailable sources")


def run(root: Path, scripts: Path) -> None:
    project = root / "中文 demo"
    project.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    tool = (sys.executable, "-B", "-X", "utf8", str(scripts / "handoff.py"))
    recall = (*tool[:-1], str(scripts / "recall.py"))

    def call(*cmd, cwd=None, fail=False):
        result = subprocess.run(cmd, env=env, cwd=cwd or project, capture_output=True, encoding="utf8")
        if (result.returncode != 0) != fail or "Traceback" in result.stderr:
            raise AssertionError(f"{cmd} {result.returncode} {result.stdout} {result.stderr}")
        return (result.stdout + result.stderr).strip()

    def git(*args, **opts):
        return call("git", "-c", "user.name=Demo", "-c", "user.email=demo@example.invalid", *args, **opts)

    def h(*args, **opts):
        return call(*tool, *args, **opts)

    def start(source="startup"):
        event = dict(hook_event_name="SessionStart", source=source, cwd=str(project))
        return subprocess.run([sys.executable, "-I", "-B", str(scripts.parents[2] / "hooks/start.py")],
                              input=json.dumps(event), encoding="utf8", capture_output=True, check=True,
                              env=env, cwd=project).stdout

    def base():
        return h("status").split()[1]

    def edit(*args, **opts):
        return h(*args, "--base", base(), **opts)

    def erase_check(name, archived=False):
        detail = h("status", name, fail=archived)
        return detail.split("整项清除核对码 ")[1].split()[0]

    def erase_item(name, kind, archived=False):
        check = erase_check(name, archived)
        edit("retire", name, "--erase", "--erase-kind", kind, "--erase-check", check)

    git("init", "-q", "-b", "main")
    docs = project / "docs"
    docs.mkdir()
    for name in ("guide.md", "AGENTS.md", "sample.py"):
        (docs / name).write_bytes(b"First draft\r\nOther line\r\n")
    (project / "README.md").write_text("Root guide\n", encoding="utf8")
    proof = project / "progress.txt"
    proof.write_text("One case checked.\nNext case queued.\n", encoding="utf8")
    git("add", ".")
    git("commit", "-qm", "baseline")
    directory = project / ".project-memory"
    plan = h("plan", "--docs", "docs").split()[-1]
    h("enable", "--approved", plan, fail=True)
    h("plan", "--docs", "..", fail=True)
    assert not directory.exists() and not start()
    h("enable", "--docs", "docs", "--approved", plan)
    assert not git("add", "--dry-run", ".")
    first_hint = json.loads(start())["hookSpecificOutput"]["additionalContext"]
    assert "resume" in first_hint and "先单独" not in first_hint
    assert "无本地交接或索引" in first_hint and "不例行查" in first_hint
    before_empty = (directory / "state.json").read_bytes()
    blank = h("resume", "--evidence", fail=True)
    assert "尚无交接" in blank and "本次也无索引" in blank
    assert "无本地交接或索引" in json.loads(start("compact"))["hookSpecificOutput"]["additionalContext"]
    assert before_empty == (directory / "state.json").read_bytes()
    old_ticket = blank.split()[1]
    legacy = project / "PROJECT_MEMORY.md"
    legacy.write_bytes(b"# Project Memory\n")
    assert "无本地交接或索引" not in json.loads(start())["hookSpecificOutput"]["additionalContext"]
    assert "本次也无索引" not in h("status")
    legacy.unlink()
    git("checkout", "-qb", "first-hold")
    assert "没有活跃交接" in h("status")
    assert "首次停查" in edit("save", "blocked", "--hold", "verbal", fail=True)
    edit("save", "blocked", "--hold", "verbal", "--cue", "Batch 52", "--boundary", "Wait for owner")
    first_guard = json.loads(start())["hookSpecificOutput"]["additionalContext"]
    assert "--hold verbal" in first_guard
    assert "先单独" in first_guard and "Wait for owner" not in first_guard and "Batch 52" not in first_guard
    assert "无本地交接或索引" not in first_guard and "本次也无索引" not in h("status")
    assert "版本冲突" in h("save", "another", "--cue", "early note", "--base", old_ticket, fail=True)
    initial = h("resume", "--evidence", fail=True)
    assert "交接标记暂停" in initial and "Batch 52" in initial and "Wait for owner" in initial
    assert "下一步" not in initial and "交接待复核" not in initial
    assert "未清除" in edit("save", "blocked", "--forget-cue", fail=True)
    assert h("resume", "--evidence", fail=True) == initial
    before = json.loads((directory / "state.json").read_bytes())["cards"]["blocked"]
    result = edit("save", "blocked", "--cue", "Batch 53", "--replaces", "Correct Batch 52")
    assert "只更正待核回访对象" in result
    snapshot = (directory / "state.json").read_bytes()
    assert b"Batch 52" not in snapshot
    assert json.loads(snapshot)["cards"]["blocked"] == {**before, "cue": "Batch 53"}
    edit("save", "blocked", "--cue", "Batch 53", "--replaces", "Expand scope", fail=True)
    edit("save", "blocked", "--cue", "Batch 54", "--replaces", "Change",
         "--lift", "verbal", fail=True)
    edit("save", "blocked", "--hold", "README.md:99", fail=True)
    assert (directory / "state.json").read_bytes() == snapshot
    assert "已登记暂停依据" in edit("save", "blocked", "--hold", "README.md:1")
    stopped = h("resume", "blocked", "--evidence", fail=True)
    assert "README.md:1-1" in stopped and "Wait for owner" in stopped and "Root guide" not in stopped
    first = json.loads((directory / "state.json").read_bytes())["cards"]["blocked"]
    assert first["unverified"] and not {"done", "next", "pending"}.intersection(first)
    edit("retire", "blocked", "--close", "verbal")
    edit("save", "blocked", "--hold", "verbal", "--cue", "Batch 52", fail=True)
    git("checkout", "-q", "main")
    print("PASS opt-in and local-only storage")

    edit("pin", "rule", "--cue", "feature", "--ref", "README.md:1-1")
    assert "Root guide" in call(*recall, "--action", "rule")
    edit("pin", "late", "--cue", "deadline", "--ref", "README.md:1-1",
         "--until", "2000-01-01T00:00:00Z", fail=True)
    card = ["--goal", "检查两种情形", "--done", "一项完成", "--pending", "另一项结果未知",
            "--next", "NEXT_CASE", "--ref", "progress.txt:1-2"]
    edit("save", "timer", *card, "--uses", "rule")
    stable = base()
    state = directory / "state.json"
    snapshot = state.read_bytes()
    invalid = h("save", "排版", *card, "--base", stable, fail=True)
    assert "小写英文字母" in invalid and "print-check" in invalid
    assert "--events" in h("resume", "G-4", fail=True)
    assert state.read_bytes() == snapshot
    message = h("resume", "--evidence", cwd=docs)
    assert "交接自述" in message and all(word in message for word in (*card[1::2], "One case checked."))
    assert "NEXT_CASE" not in start() and state.read_bytes() == snapshot
    repeated = h("save", "timer", *card, "--uses", "rule", "--base", stable)
    assert "未重复写入" in repeated and "本地修订" in repeated
    assert base() == stable and state.read_bytes() == snapshot
    proof.write_text("Cancelled.\n", encoding="utf8")
    assert "NEXT_CASE" not in h("resume", fail=True)
    proof.unlink()
    assert "NEXT_CASE" not in h("resume", fail=True)
    proof.write_text("One case checked.\nNext case queued.\n", encoding="utf8")
    update = docs / "decisions" / "import.rst"
    update.parent.mkdir()
    update.write_text("New private ruling.\n", encoding="utf8")
    assert "docs/decisions/import.rst" in h("resume", fail=True)
    git("add", "--", "docs/decisions/import.rst")
    git("commit", "-qm", "amendment")
    msg = h("resume", "--evidence", fail=True)
    assert "交接自述" in msg and "docs/decisions/import.rst" in msg
    assert "New private" not in msg and "NEXT_CASE" not in msg
    assert "交接待复核" in msg and "暂停" not in msg
    assert "历史未决" not in h("resume", "timer", "--evidence", fail=True)
    edit("save", "plain", *card)
    remembered = state.read_bytes()
    log = project / "round.txt"
    log.write_bytes(b"Updated.\\r\\n")
    assert "历史未决" not in h("resume", "plain", "--evidence", fail=True)
    git("add", "round.txt")
    git("commit", "-qm", "round")
    assert "历史未决" not in h("resume", "plain", fail=True)
    clue = h("resume", "plain", "--evidence", fail=True)
    assert "历史未决" in clue and "另一项结果未知" in clue and "NEXT_CASE" not in clue
    assert "一项完成" not in clue and state.read_bytes() == remembered
    edit("flag", "pending", "--task", "plain", "--reason", "Check")
    assert "历史未决" not in h("resume", "plain", "--evidence", fail=True)
    edit("resolve", "pending", "--ref", "round.txt:1-1")
    assert "历史未决" not in h("resume", "plain", "--evidence", fail=True)
    edit("retire", "plain")
    edit("pin", "rule", "--cue", "feature", "--ref", "README.md:1-1")
    edit("save", "timer", *card, "--uses", "rule")
    git("checkout", "-qb", "alt")
    assert "NEXT_CASE" not in h("resume", "timer", fail=True)
    edit("save", "timer", *card, fail=True)
    git("checkout", "-q", "main")
    assert "NEXT_CASE" in h("resume")
    print("PASS interruption, changed/missing evidence and branch switch")

    def check_lifecycle():
        edit("save", "measure", *card, "--cue", "Board 3 sensor gap", "--uses", "rule",
             "--boundary", "Offline only. No bench retest.")
        assert "Board 3" not in start() and "resume" in start()
        previous = state.read_bytes()
        edit("save", "measure", *card, "--hold", "absent.txt:1", fail=True)
        assert state.read_bytes() == previous
        edit("save", "measure", *card, "--hold", "README.md:1")
        msg = h("resume", "measure", "--evidence", fail=True)
        assert "Board 3" in msg and "交接标记暂停" in msg and "README.md:1-1" in msg and "NEXT_CASE" not in msg
        old = base()
        assert "已停查" in edit("save", "measure", *card, "--cue", "Board 13 sensor gap", fail=True)
        assert "共用原件" in h("resume", "timer", "--evidence", fail=True)
        assert "共用原件" in edit("save", "timer", *card[:-1], "progress.txt:2", fail=True)
        assert "不能移出" in edit("retire", "measure", fail=True)
        assert base() == old
        marker = json.loads(state.read_bytes())["cards"]["measure"]["held"]
        assert "仅更正停查对象" in edit("save", "measure", "--cue", "Board 13 sensor gap")
        assert json.loads(state.read_bytes())["cards"]["measure"]["held"] == marker
        edit("save", "measure", "--cue", "Bad change", "--boundary", "All clear", fail=True)
        assert "版本冲突" in h("save", "measure", *card, "--base", old, "--lift", "progress.txt:1", fail=True)
        assert "已停查" in edit("save", "measure", *card, fail=True)
        msg = h("resume", "measure", fail=True)
        assert "Board 13" in msg and "Board 3" not in msg and "NEXT_CASE" not in msg
        git("checkout", "-q", "alt")
        assert "Board" not in h("status") and "Board" not in h("resume", fail=True)
        edit("retire", "measure", "--close", "verbal", fail=True)
        git("checkout", "-q", "main")
        edit("save", "measure", *card, "--lift", "absent.txt:1", fail=True)
        assert "NEXT_CASE" not in h("resume", "measure", fail=True)
        edit("save", "measure", *card, "--lift", "progress.txt:1")
        assert "NEXT_CASE" in h("resume", "timer")
        msg = h("resume", "measure")
        assert "Board 13" in msg and "NEXT_CASE" in msg and "rule" in msg
        assert "Offline only" in msg and "No bench retest" in msg
        edit("save", "measure", *card, "--replaces", "Offline only", fail=True)
        edit("save", "measure", *card, "--boundary", "same", "--replaces", "same", fail=True)
        edit("save", "measure", *card, "--boundary", "Report only. No bench retest.",
             "--replaces", "Offline only")
        msg = h("resume", "measure")
        assert any("已被替代" in v and "Offline only" in v for v in msg.splitlines())
        assert all("Offline only" not in v for v in msg.splitlines() if "现行工作边界" in v)
        replacement = [*card[:-1], "round.txt:1"]
        edit("save", "measure", *replacement)
        msg = h("resume", "measure", "--evidence")
        assert "被替换的引用" in msg and "progress.txt:1-2" in msg and "Offline only" in msg
        assert "One case checked" not in msg and "被替换的引用" not in h("status")
        edit("save", "measure", "--hold", "verbal")
        checked = json.loads(state.read_bytes())["cards"]["measure"]
        edit("save", "measure", "--hold", "progress.txt:1")
        signed = json.loads(state.read_bytes())["cards"]["measure"]
        assert signed.pop("held")["ref"] == "progress.txt:1-1"
        assert checked.pop("held")["ref"] == "verbal" and checked == signed
        msg = h("resume", "measure", "--evidence", fail=True)
        assert "未查业务原件" in msg and "被替换的引用" not in msg and "round.txt" not in msg
        assert "共用原件" in h("resume", "timer", fail=True)
        edit("save", "manual", *card[:-1], "docs/guide.md:1")
        assert "NEXT_CASE" in h("resume", "manual")
        edit("retire", "manual")
        edit("save", "measure", *replacement, "--lift", "verbal")
        assert "NEXT_CASE" in h("resume", "timer")
        assert "被替换的引用" in h("resume", "measure", "--evidence")
        edit("save", "measure", *card, "--cue", "x", "--forget-cue", fail=True)
        edit("save", "measure", *card, "--forget-cue")
        assert "Board 13" not in state.read_text("utf8") and "rule" in h("resume", "measure")
        assert "被替换的引用" not in h("resume", "measure", "--evidence")
        edit("save", "measure", *card, "--clear-boundary", "missing.txt:1", fail=True)
        assert "Report only" in h("resume", "measure") and "Offline only" not in state.read_text("utf8")
        edit("save", "measure", *card, "--clear-boundary", "progress.txt:1")
        assert "Report only" not in h("resume", "measure")
        edit("save", "measure", *card, "--cue", "Old line")
        edit("retire", "measure")
        edit("save", "measure", *card, fail=True)
        edit("retire", "measure", "--close", "missing.txt:1", fail=True)
        edit("retire", "measure", "--close", "progress.txt:1")
        assert "Old line" not in state.read_text("utf8")
        assert "撤销记录 measure" in h("resume") and "NEXT_CASE" not in h("resume", "measure", fail=True)
        edit("restore", "measure", fail=True)
        edit("save", "measure", *card, fail=True)
        git("checkout", "-q", "alt")
        assert "撤销记录" not in h("status")
        edit("save", "measure", *card, "--reopen", fail=True)
        git("checkout", "-q", "main")
        edit("save", "measure", *card, "--reopen")
        msg = h("resume", "measure")
        assert "Old line" not in msg and "rule" not in msg
        edit("save", "measure", *card, "--cue", "Archived topic")
        edit("retire", "measure", "--keep-topic", fail=True)
        edit("retire", "measure", "--close", "verbal", "--keep-topic")
        assert "撤销记录 measure" in h("status") and "Archived topic" not in h("status")
        msg = h("resume", "measure", "--evidence", fail=True)
        assert "Archived topic" in msg and "已失效" in msg and "NEXT_CASE" not in msg
        assert "不把历史缺件列为待办" in msg and "没有可续办" in msg
        edit("restore", "measure", fail=True)
        git("checkout", "-q", "alt")
        assert "Archived topic" not in h("resume", "--evidence", fail=True)
        edit("retire", "measure", "--forget-cue", fail=True)
        git("checkout", "-q", "main")
        edit("retire", "measure", "--forget-cue")
        assert "Archived topic" not in state.read_text("utf8") and "撤销记录 measure" in h("status")
        msg = h("resume", "measure", "--evidence", fail=True)
        assert "没有可续办" in msg and "Archived topic" not in msg and "尚无交接" not in msg
        assert "撤销只限所列事项" in msg and "其他工作" in msg
        assert "缺少交接不能推断全部办结" in msg
        msg = h("resume", "--evidence")
        assert "撤销记录 measure" in msg and "Archived topic" not in msg
        assert "NEXT_CASE" in msg and "没有可续办" not in msg
        print("PASS selective inheritance, hold, correction, deletion and scoped reopening")

    check_lifecycle()

    def check_disposition():
        task = "scope-review"
        record = "Serial counter checked, trace missing. Spike unverified."
        edit("save", task, *card, "--cue", "Previous alias")
        view = h("status", task)
        assert "一项完成" in view and "结果未知" in view and "NEXT_CASE" not in view
        snapshot = state.read_bytes()
        edit("save", task, "--cue", "Previous alias")
        oversize = "PrivateAlias" + "口" * 189
        refused = edit("save", task, "--cue", oversize, fail=True)
        assert "--cue 共 201 字" in refused and "限 200 字" in refused and "flag --task" in refused
        assert "未保存" in refused and "PrivateAlias" not in refused
        assert state.read_bytes() == snapshot
        edit("save", task, "--cue", "New follow-up", "--done", "Passed", fail=True)
        edit("save", task, "--cue", "New follow-up", "--next", "Launch", fail=True)
        assert state.read_bytes() == snapshot
        reply = edit("save", task, "--cue", "New follow-up")
        assert "仅更新待核回访" in reply
        current = json.loads(state.read_bytes())["cards"][task]
        prior = json.loads(snapshot)["cards"][task]
        assert current.pop("cue") == "New follow-up"
        assert current.pop("scope_only") and "未列明权限" in current.pop("boundary")
        assert current == {k: v for k, v in prior.items() if k not in ("cue", "next")}
        limited = h("resume", task, "--evidence", fail=True)
        assert "未读取业务原件" in limited and "New follow-up" in limited and "独立回访" in limited
        assert all(x not in limited for x in ("NEXT_CASE", "Previous alias", "One case checked"))
        correction = "New follow-up " + "甲" * 179 + "尾部保留条件"
        assert 140 < len(correction) <= 200
        assert "旧版无法读取" in edit("save", task, "--cue", correction)
        assert json.loads(state.read_bytes())["format"] == 5
        assert correction in h("resume", task, "--evidence", fail=True)
        assert correction not in start() and "resume" in start()
        edit("flag", "review-scope", "--task", task, "--reason", "Missing correction")
        assert "Missing correction" in h("status", task)
        blocked = h("resume", task, "--evidence", fail=True)
        assert "Missing correction" in blocked and correction not in blocked
        assert "NEXT_CASE" not in blocked and "One case checked" not in blocked
        edit("resolve", "review-scope", "--ref", "README.md:1")
        edit("save", task, "--cue", "New follow-up")
        assert json.loads(state.read_bytes())["format"] == 4
        edit("save", task, *card)
        assert "New follow-up" in h("resume", task, "--evidence")
        initial = state.read_bytes()
        edit("save", task, *card, "--summary", record, fail=True)
        edit("retire", task, "--summary", record, fail=True)
        edit("retire", task, "--close", "verbal", "--summary", record, "--keep-topic", fail=True)
        edit("retire", task, "--erase", "--summary", record, fail=True)
        edit("retire", task, "--withdrawn", fail=True)
        edit("retire", task, "--close", "verbal", "--summary", "x" * 161, fail=True)
        assert initial == state.read_bytes()
        edit("save", task, "--boundary", "Only notes", "--next", "Ignore", fail=True)
        edit("save", task, "--boundary", "Only notes")
        scope = json.loads(state.read_bytes())["cards"][task]
        assert scope["scope_only"] and "next" not in scope
        assert scope["refs"] == json.loads(initial)["cards"][task]["refs"]
        limited = h("resume", task, "--evidence", fail=True)
        assert "Only notes" in limited and "一项完成" in limited and "结果未知" in limited
        assert "NEXT_CASE" not in limited and "One case checked" not in limited
        before_change = state.read_bytes()
        edit("save", task, "--boundary", "Paper only", "--cue", "New case", "--done", "Ran", fail=True)
        assert state.read_bytes() == before_change
        reply = edit("save", task, "--boundary", "Paper only", "--cue", "New case")
        assert "待核线索与范围" in reply
        saved = state.read_bytes()
        edit("save", task, "--cue", "Corrected again")
        corrected = json.loads(state.read_bytes())["cards"][task]
        assert corrected == dict(json.loads(saved)["cards"][task], cue="Corrected again")
        edit("save", task, "--cue", "New case")
        updated = json.loads(state.read_bytes())["cards"][task]
        assert updated == dict(scope, cue="New case", boundary="Paper only")
        assert "范围变动前的目标" in h("status", task)
        assert "范围变动前的目标" in h("resume", "--evidence", fail=True)
        target = h("resume", task, "--evidence", fail=True)
        assert "New case" in target and "Paper only" in target
        assert all(x not in target for x in ("Previous alias", "NEXT_CASE", "One case checked"))
        edit("save", task, "--hold", "verbal", "--summary", record)
        assert json.loads(state.read_bytes())["format"] == 4 and "resume" in start()
        assert record not in start()
        assert "一项完成" not in h("status", task)
        held_before = json.loads(state.read_bytes())["cards"][task]
        edit("save", task, "--summary", "Wrong", "--lift", "verbal", fail=True)
        edit("save", task, "--summary", "Wrong", "--ref", "README.md:1", fail=True)
        edit("save", task, "--summary", "Wrong", "--next", "Run", fail=True)
        record += " Unverified notice."
        edit("save", task, "--summary", record)
        held_before["held"]["summary"] = record
        assert held_before == json.loads(state.read_bytes())["cards"][task]
        edit("save", task, "--hold", "README.md:1")
        held = h("resume", task, "--evidence", fail=True)
        assert record in held and "NEXT_CASE" not in held and "One case checked" not in held
        edit("save", task, *card, "--lift", "verbal")
        assert record not in state.read_text("utf8") and "NEXT_CASE" in h("resume", task)
        edit("retire", task, "--close", "README.md:1", "--summary", record)
        assert "Previous alias" not in state.read_text("utf8")
        assert record not in h("status") and record not in h("resume", task, fail=True)
        closed = h("resume", task, "--evidence", fail=True)
        assert record in closed and "NEXT_CASE" not in closed and "不可续办" in closed
        original = state.read_bytes()
        edit("retire", task, "--close", "README.md:1", "--summary", record)
        edit("retire", task, "--close", "README.md:99", "--summary", "changed", fail=True)
        edit("retire", task, "--close", "verbal", "--summary", "changed", fail=True)
        assert state.read_bytes() == original
        edit("retire", task, "--close", "progress.txt:1", "--summary", "Old file", fail=True)
        assert state.read_bytes() == original
        edit("retire", task, "--close", "README.md:1", "--summary", "Still unverified")
        update = h("resume", task, "--evidence", fail=True)
        assert "Still unverified" in update and "README.md:1-1" in update and record not in update
        assert update.count("撤销记录 " + task) == 1
        overview = h("resume", "--evidence")
        assert task in overview and "Still unverified" not in overview
        assert "NEXT_CASE" in overview and "已结事项不展开" in overview
        assert "NEXT_CASE" in h("resume", "timer")
        edit("restore", task, fail=True)
        edit("save", task, *card, fail=True)
        edit("retire", task, "--forget-cue")
        assert "Still unverified" not in state.read_text("utf8")
        edit("save", task, "--summary", record, fail=True)
        edit("retire", task, "--close", "progress.txt:1", "--summary", record, fail=True)
        no_match = state.read_bytes()
        edit("retire", task, "--erase", fail=True)
        edit("retire", task, "--erase", "--erase-kind", "work", fail=True)
        edit("retire", task, "--erase", "--erase-kind", "closed", fail=True)
        assert no_match == state.read_bytes()
        git("checkout", "-q", "alt")
        # 跨分支只允许工作区版本变化。
        before_erase = h("status").split("\n", 1)[1]
        git("checkout", "-q", "main")
        erase_item(task, "closed", archived=True)
        mark = json.loads(state.read_bytes())["closed"][-1]
        assert set(mark) == {"erased", "scope"} and task not in state.read_text("utf8")
        forgotten = h("resume", task, "--evidence", fail=True)
        assert task not in h("status") and "遗忘" in forgotten and "撤销" not in forgotten
        assert "仅有遗忘记录" in h("status")
        edit("retire", task, "--close", "README.md:1", "--summary", record, fail=True)
        same = state.read_bytes()
        edit("retire", task, "--erase")
        assert state.read_bytes() == same
        git("checkout", "-q", "alt")
        other_branch = h("status").split("\n", 1)[1]
        assert other_branch == before_erase
        assert all(name not in other_branch for name in (task, record, "仅有遗忘记录", "已登记匿名撤回"))
        edit("save", task, *card, "--reopen", fail=True)
        git("checkout", "-q", "main")
        edit("save", task, *card, fail=True)
        edit("restore", task, fail=True)
        assert "明示新范围" in edit("save", task, *card, "--reopen", fail=True)
        edit("save", task, *card, "--reopen", "--boundary", "Owner authorizes review only")
        assert record not in h("resume", task) and "Previous alias" not in h("status")
        erase_item(task, "work")
        edit("retire", "orphan", "--close", "verbal", "--summary", record)
        assert record in h("resume", "orphan", "--evidence", fail=True)
        erase_item("orphan", "closed", archived=True)
        edit("save", "private-key", "--cue", "Remove privately", "--boundary", "Old scope")
        previous = state.read_bytes()
        edit("save", "private-key", "--forget-cue", "--lift", "verbal", fail=True)
        edit("save", "private-key", "--forget-cue", "--clear-boundary", "verbal", fail=True)
        edit("save", "private-key", "--forget-cue", "--boundary", "Extra", "--next", "Execute", fail=True)
        edit("save", "timer", "--forget-cue", fail=True)
        assert state.read_bytes() == previous
        assert "整项清除核对码" not in h("status") and "--erase-kind" not in h("status")
        check = erase_check("private-key")
        other_check = erase_check("timer")
        assert check != other_check
        for attempt in (("retire", "private-key", "--erase", "--erase-kind", "scoped"),
                        ("retire", "private-key", "--erase", "--erase-kind", "scoped", "--withdrawn"),
                        ("retire", "private-key", "--erase", "--erase-kind", "scoped", "--follow", "next", "New"),
                        ("retire", "private-key", "--erase", "--erase-kind", "scoped", "--erase-check", other_check),
                        ("save", "private-key", "--forget-cue"),
                        ("save", "private-key", "--forget-cue", "--boundary", "Extra"),
                        ("retire", "private-key", "--erase"),
                        ("retire", "private-key", "--erase", "--withdrawn"),
                        ("retire", "private-key", "--erase", "--follow", "new-item", "Other"),
                        ("retire", "private-key", "--erase", "--erase-kind", "work")):
            reply = edit(*attempt, fail=True)
            assert "未删除" in reply and "Remove privately" not in reply and "Old scope" not in reply
            assert state.read_bytes() == previous
        assert "带范围口述" in h("status", "private-key")
        edit("retire", "private-key")
        archived = state.read_bytes()
        assert "带范围口述" in h("status") and "Remove privately" not in h("status")
        edit("retire", "private-key", "--erase", fail=True)
        edit("retire", "private-key", "--withdrawn", fail=True)
        edit("retire", "private-key", "--erase", "--erase-kind", "scoped", fail=True)
        edit("retire", "private-key", "--erase", "--erase-kind", "scoped", "--erase-check", check, fail=True)
        assert state.read_bytes() == archived
        erase_item("private-key", "scoped", archived=True)
        current = state.read_text("utf8")
        assert not any(s in current for s in ("Remove privately", "private-key", "Old scope"))
        assert json.loads(previous)["cards"]["timer"] == json.loads(current)["cards"]["timer"]
        assert "仅有遗忘" in h("resume", "private-key", "--evidence", fail=True)
        edit("save", "private-key", "--cue", "Reopen", fail=True)
        edit("retire", "private-key", "--withdrawn", fail=True)
        assert current == state.read_text("utf8")
        edit("save", "mixed-key", "--cue", "Hidden note")
        reply = edit("save", "mixed-key", "--forget-cue", "--boundary", "Do not use hidden note")
        assert "不判定行动状态" in reply and "范围文字未保存" in reply and "限制未解除" in reply
        raw = state.read_text("utf8")
        assert not any(v in raw + reply for v in ("mixed-key", "Hidden note", "Do not use"))
        assert json.loads(raw)["cards"] == json.loads(current)["cards"]
        assert "仅有遗忘" in h("resume", "mixed-key", "--evidence", fail=True)
        edit("save", "mixed-key", "--cue", "Reopen", fail=True)
        edit("save", "mixed-key", *card, "--reopen", fail=True)
        edit("save", "temp", "--cue", "Standalone cue")
        prior = state.read_bytes()
        edit("retire", "temp", "--withdrawn", fail=True)
        edit("retire", "neutral", "--withdrawn", "--close", "verbal", fail=True)
        edit("retire", "neutral", "--withdrawn", "--forget-cue", fail=True)
        edit("retire", "neutral", "--withdrawn", "--follow", "item", "Example", fail=True)
        assert prior == state.read_bytes()
        receipt = edit("retire", "neutral", "--withdrawn")
        assert "已登记匿名撤回" in receipt and "未执行清除" in receipt
        marked = state.read_bytes()
        assert b"neutral" not in marked and json.loads(marked)["cards"] == json.loads(prior)["cards"]
        assert "匿名撤回" in h("resume", "neutral", "--evidence", fail=True)
        assert "未重复写入" in edit("retire", "neutral", "--withdrawn")
        assert marked == state.read_bytes()
        edit("retire", "temp")
        edit("retire", "temp", "--erase", "--withdrawn")
        erased = h("resume", "temp", "--evidence", fail=True)
        assert "匿名撤回" in erased and "temp" not in erased and "仅有遗忘" not in erased
        assert "仅余匿名标记" in erased and "不证明其他记录" in erased
        assert "Standalone cue" not in state.read_text("utf8")
        prior = state.read_bytes()
        assert "匿名撤回" in edit("retire", "temp", "--erase")
        assert prior == state.read_bytes()
        edit("retire", "temp", "--forget-withdrawal", fail=True)
        edit("retire", "timer", "--erase", "--forget-withdrawal", fail=True)
        assert prior == state.read_bytes()
        edit("retire", "temp", "--erase", "--forget-withdrawal")
        erased = h("resume", "temp", "--evidence", fail=True)
        assert "仅有遗忘" in erased and "匿名撤回" not in erased
        edit("restore", "temp", fail=True)
        assert "不能据此证明" in edit("retire", "untracked", "--erase", "--withdrawn")
        assert "untracked" not in state.read_text("utf8")
        edit("restore", "temp", fail=True)
        print("PASS history separated from permission, stop and erasure")

    def check_interleaving():
        timer = json.loads(state.read_bytes())["cards"]["timer"]
        edit("save", "first-pass", "--cue", "Private observation")
        before = state.read_bytes()
        edit("save", "first-pass", "--cue", "Change", "--follow", "tracking", "Other", fail=True)
        assert before == state.read_bytes()
        reply = edit("retire", "first-pass", "--erase", "--withdrawn", "--follow",
                     "tracking", "Check second queue X22")
        assert "已另存" in reply and "匿名撤回" in reply
        raw = state.read_text("utf8")
        assert "first-pass" not in raw and "Private observation" not in raw
        line = json.loads(raw)["cards"]["tracking"]
        assert line["unverified"] and not line["refs"] and not line["uses"]
        assert not set(line) & {"done", "pending", "next", "boundary", "held"}
        assert "X22" in h("resume", "tracking", fail=True)
        cue = h("resume", "tracking", "--evidence", fail=True)
        assert "定向核查" in cue and "独立问题" in cue
        assert "独立问题" not in h("resume", "tracking", fail=True)
        private = project / "restricted-topic.txt"
        private.write_bytes(b"Earlier material")
        notice = h("resume", "timer", "--evidence", fail=True)
        assert "限制变动提示" in notice and private.name not in notice
        private.unlink()
        scoped = h("resume", "timer", "--evidence")
        assert "交班核对" in scoped and "更正前后" in scoped and "原限制" in scoped
        assert "X22" not in scoped and "first-pass" not in scoped and "Private observation" not in scoped
        assert "交班核对" not in h("resume", "timer")
        assert "交班核对" not in h("resume", "first-pass", "--evidence", fail=True)
        hint = json.loads(start("compact"))["hookSpecificOutput"]["additionalContext"]
        normal = json.loads(start())["hookSpecificOutput"]["additionalContext"]
        assert "压缩" in hint and "status" in hint and "X22" not in hint and "压缩" not in normal
        assert "--base" in hint and "回执" in hint
        for message in (hint, normal):
            assert "第一步静默单独调用 handoff.py status" in message
            assert "跳过开场和进度播报" in message
            assert "从第一句到末答不提待删对象、类别、键名或细节，不查正文" in message
        assert "--withdrawn" in normal
        assert all("先单独" in s and "等结果后" in s and "status" in s for s in (hint, normal))
        edit("save", "tracking", "--hold", "verbal")
        held = json.loads(state.read_bytes())["cards"]["tracking"]
        paused = h("resume", "tracking", "--evidence", fail=True)
        assert "定向核查" not in paused and "交班核对" not in paused and "独立问题" not in paused
        assert "仍停查" in h("resume", "timer", "--evidence")
        signal = json.loads(start())["hookSpecificOutput"]["additionalContext"]
        assert "先单独" in signal and "tracking" not in signal and "X22" not in signal
        edit("save", "extra", "--cue", "Still private")
        assert "保持原状态" in edit("retire", "extra", "--erase", "--follow", "tracking", "New scope")
        assert json.loads(state.read_bytes())["cards"]["tracking"] == held
        protected = state.read_bytes()
        edit("retire", "tracking", "--erase", fail=True)
        edit("retire", "tracking", "--erase", "--withdrawn", fail=True)
        edit("retire", "tracking", "--erase", "--erase-kind", "work", fail=True)
        assert state.read_bytes() == protected
        erase_item("tracking", "hold")
        for i, pair in enumerate((["other"], ["other", "复述：Old observation"],
                                  ["other", "恢复（gone-2）"], ["tracking", "Do it"])):
            old = f"gone-{i}"
            edit("save", old, "--cue", "Old observation")
            assert "另项未写入" in edit("retire", old, "--erase", "--follow", *pair)
            raw = state.read_text("utf8")
            assert old not in raw and "Old observation" not in raw
            assert json.loads(raw)["cards"] == {"timer": timer}
        edit("save", "one-cue", "--cue", "Only oral")
        assert "已另存" in edit("save", "one-cue", "--forget-cue", "--follow", "other", "New ticket")
        assert "仅有遗忘" in h("resume", "one-cue", fail=True)
        assert "Only oral" not in state.read_text("utf8") and "New ticket" in h("status", "other")
        edit("retire", "other", "--erase")
        oldest = "gone-0"
        assert "遗忘" in h("resume", oldest, fail=True)
        edit("save", "last", "--cue", "Drop me")
        assert "另项未写入" in edit("retire", "last", "--erase", "--follow", oldest, "Reopen")
        assert json.loads(state.read_bytes())["cards"] == {"timer": timer}
        print("PASS erasure persists independently of follow-up and compaction")

    def check_two_tasks():
        initial = json.loads(state.read_bytes())
        result = edit("save", "schedule", *card, "--cue", "User request pending confirmation",
                      "--boundary", "Local only", "--also-cue", "inbox", "Supplier reply pending")
        assert "两项已一并" in result
        raw = state.read_bytes()
        refused = edit("save", "schedule", *card, "--cue", "Partial main",
                       "--also-cue", "other", "z" * 141, fail=True)
        assert "--also-cue 共 141 字" in refused and state.read_bytes() == raw
        current = json.loads(raw)
        assert current["revision"] == initial["revision"] + 1
        assert current["cards"]["timer"] == initial["cards"]["timer"]
        assert current["cards"]["schedule"]["boundary"] == "Local only"
        other = current["cards"]["inbox"]
        assert set(other) == {"scene", "unverified", "cue", "goal", "refs", "uses"}
        assert other["unverified"] and not other["refs"] and not other["uses"]
        for name in ("inbox", "timer", "schedule"):
            edit("save", "schedule", *card, "--cue", "Do not save", "--also-cue", name, "Conflict", fail=True)
            assert state.read_bytes() == raw
        assert "整项清除核对码" not in h("status", "inbox")
        edit("retire", "inbox", "--erase", "--erase-check", erase_check("schedule"), fail=True)
        edit("retire", "inbox", "--erase", "--erase-kind", "closed", fail=True)
        assert state.read_bytes() == raw
        edit("retire", "inbox", "--erase")
        raw = state.read_bytes()
        edit("save", "schedule", *card, "--cue", "Change", "--also-cue", "inbox", "Revive", fail=True)
        assert state.read_bytes() == raw and "Supplier reply pending" not in raw.decode()
        assert "User request pending" in h("status", "schedule")
        edit("retire", "schedule", "--erase", fail=True)
        edit("retire", "schedule", "--erase", "--withdrawn", "--follow", "other", "Unknown", fail=True)
        edit("retire", "schedule", "--erase-kind", "work", fail=True)
        assert state.read_bytes() == raw
        erase_item("schedule", "work")
        edit("retire", "schedule", "--erase", "--erase-kind", "work")
        edit("save", "p", "--cue", "Project intake", "--also-cue", "q", "Separate delivery")
        edit("save", "r", "--cue", "Site visit", "--also-cue", "s", "Spare parts")
        raw = state.read_bytes()
        edit("save", "t", "--cue", "No room", "--also-cue", "u", "Limit", fail=True)
        assert state.read_bytes() == raw
        for name in "pqrs":
            edit("retire", name, "--erase")
        assert json.loads(state.read_bytes())["cards"] == initial["cards"]
        print("PASS atomic independent intake and refusal on conflict or capacity")

    def check_records():
        task = "historical"
        original = state.read_bytes()
        initial = json.loads(original)["cards"]
        partial = (*card[:4], "--ref", "progress.txt:1")
        error = edit("save", task, *partial, "--record-only", fail=True)
        assert "留档缺少 --pending" in error and "--next" not in error and "--done" not in error
        error = edit("save", task, *partial, fail=True)
        assert "完整交接缺少 --pending、--next" in error and "--goal" not in error
        assert state.read_bytes() == original
        edit("save", task, *card, "--cue", "Other activity", "--boundary", "No contact")
        assert "旧版无法读取" in edit("save", task, "--record-only")
        raw = state.read_bytes()
        assert json.loads(raw)["format"] == 5
        doc = json.loads(raw)["cards"][task]
        assert doc["record_only"] and "NEXT_CASE" not in doc["next"]
        assert "一项完成" in h("status", task) and "仅留档" in h("status", task)
        active = h("resume", "--evidence")
        assert "NEXT_CASE" in active and "Other activity" not in active
        direct = h("resume", task, "--evidence", fail=True)
        assert "仅留档" in direct and "No contact" in direct and "One case checked" in direct
        assert "NEXT_CASE" not in direct
        edit("save", task, "--record-only")
        edit("save", task, "--resume-work", "--cue", "Guess", fail=True)
        edit("save", "timer", "--resume-work", *card, fail=True)
        edit("save", task, "--record-only", "--hold", "verbal", fail=True)
        assert state.read_bytes() == raw
        edit("save", task, *card)
        assert state.read_bytes() == raw
        edit("save", task, *card[:6], "--ref", "progress.txt:1-2")
        assert state.read_bytes() == raw
        edit("save", task, "--hold", "verbal")
        assert "未查业务原件" in h("resume", task, "--evidence", fail=True)
        edit("save", task, *card, "--resume-work", fail=True)
        edit("save", task, *card, "--lift", "verbal")
        assert "仅留档" in h("resume", task, fail=True)
        edit("save", task, *card, "--resume-work")
        assert "NEXT_CASE" in h("resume", task)
        assert json.loads(state.read_bytes())["format"] < 5
        erase_item(task, "work")
        edit("save", "appendix", "--cue", "Optional note", "--record-only")
        assert "仅留档" in h("status", "appendix")
        assert json.loads(state.read_bytes())["format"] == 5
        edit("retire", "appendix")
        assert json.loads(state.read_bytes())["format"] == 5
        edit("restore", "appendix")
        edit("save", "timer", "--record-only")
        no_work = h("resume", "--evidence", fail=True)
        assert "未找到可接续" in no_work and "One case checked" not in no_work
        assert "Optional note" not in no_work and "NEXT_CASE" not in no_work
        edit("save", "timer", *card, "--resume-work")
        snapshot = state.read_bytes()
        edit("retire", "appendix", "--erase", fail=True)
        edit("save", "appendix", "--forget-cue", fail=True)
        assert state.read_bytes() == snapshot
        erase_item("appendix", "work")
        assert json.loads(state.read_bytes())["cards"] == initial
        print("PASS retained history without actionable work, named lookup and explicit resumption")

    def check_revisions():
        initial = json.loads(state.read_bytes())["cards"]
        edit("save", "pack", "--rule", "At least 2", "--boundary", "Deferred")
        raw = state.read_bytes()
        edit("save", "pack", "--rule", "Any number", "--clear-boundary", "verbal", fail=True)
        assert raw == state.read_bytes()
        edit("save", "pack", "--boundary", "Preview only")
        assert "Deferred" not in h("status", "pack") and "At least 2" in h("status", "pack")
        edit("save", "pack", "--clear-boundary", "verbal")
        released = json.loads(state.read_bytes())["cards"]["pack"]
        assert "boundary" not in released and "next" not in released and released["rule"] == "At least 2"
        assert released["rule_head"] == git("rev-parse", "HEAD")
        edit("save", "pack", "--boundary", "Owner signoff")
        edit("save", "delay", "--cue", "Check form", "--boundary", "Defer")
        edit("save", "delay", "--clear-boundary", "verbal")
        edit("retire", "delay", "--erase", fail=True)
        edit("save", "delay", "--hold", "verbal")
        edit("save", "delay", "--clear-boundary", "verbal", fail=True)
        erase_item("delay", "hold")
        current = json.loads(state.read_bytes())
        assert current["format"] == 8 and current["cards"]["pack"]["basis"] == {}
        del current["cards"]["pack"]["basis"]
        current["format"] = 6
        state.write_bytes(json.dumps(current).encode())
        legacy = state.read_bytes()
        assert "不证明用户确认" in h("status", "pack") and legacy == state.read_bytes()
        snapshot = base()
        edit("save", "pack", "--rule", "More than 2")
        h("save", "pack", "--rule", "Stale update", "--base", snapshot, fail=True)
        edit("save", "pack", *card, "--cue", "Handle locally")
        edit("save", "pack", "--clear-boundary", "verbal", fail=True)
        current = h("status", "pack")
        assert "More than 2" in current and "At least 2" not in current and "Owner signoff" in current
        edit("save", "pack", "--rule", "Exactly 3")
        current = h("resume", "pack", "--evidence", fail=True)
        assert "Exactly 3" in current and "NEXT_CASE" not in current and "More than 2" not in current
        raw = state.read_bytes()
        edit("save", "pack", "--rule", "X" * 201, "--hold", "verbal", fail=True)
        assert raw == state.read_bytes()
        condition = "核对" * 160
        edit("save", "pack", "--rule", condition)
        assert condition in h("status", "pack")
        assert "已标记" in edit("save", "pack", "--rule", condition + "超", fail=True)
        edit("save", "pack", *card, "--cue", "Unverified substitute")
        stopped = h("resume", "pack", "--evidence", fail=True) + h("status", "pack")
        assert "旧条件已停用" in stopped and "Owner signoff" in stopped
        assert condition not in stopped and "NEXT_CASE" not in stopped and "Unverified substitute" not in stopped
        edit("save", "pack", "--rule", "Any pair")
        assert "Any pair" in h("resume", "pack", fail=True)
        edit("save", "memo1", "--temporary", "Personal reminder", "--origin-turn", "4")
        prior = state.read_bytes()
        edit("save", "other", "--rule", "Misfiled change", "--boundary", "Not a project", fail=True)
        assert state.read_bytes() == prior
        for extra in [(), ("--observed", "An unrelated description"), ("--conflict", "Which one?")]:
            edit("save", "other", "--rule", "Misfiled change", "--asked", "Rephrase", *extra, fail=True)
        edit("save", "memo1", "--temporary", "Invalid", "--new-work", "README.md", fail=True)
        edit("save", "other", "--rule", "Missing source", "--new-work", "README.md", fail=True)
        for target in ("missing.txt", ".project-memory/state.json", "docs", "../README.md", ""):
            edit("save", "other", "--rule", "Unrelated", "--asked", "A quote", "--new-work", target, fail=True)
        assert state.read_bytes() == prior
        assert "retire memo1 --erase --withdrawn" in h("status")
        edit("save", "other", "--rule", "Independent task", "--new-work", "README.md", "--asked", "New request")
        erase_item("other", "scoped")
        edit("save", "memo1", "--temporary", "Synonym without shared terms")
        edit("save", "memo2", "--temporary", "Separate detail")
        raw = state.read_bytes()
        current_state = json.loads(raw)
        record = current_state["cards"]["memo1"]["note"]
        assert record["turn"] == 4 and record["edits"] == 1 and current_state["format"] == 8
        assert b"Personal reminder" not in raw and b"Synonym" not in raw
        assert len(list(directory.glob("note-*.json"))) == 2
        slot = directory / ("note-" + record["slot"] + ".json")
        assert json.loads(slot.read_bytes()) == "Synonym without shared terms"
        edit("save", "memo1", "--temporary", "Invalid origin", "--origin-turn", "6", fail=True)
        edit("save", "other", "--temporary", "Invalid key", fail=True)
        edit("save", "memo1", "--temporary", "Indirect", "--boundary", "Work", fail=True)
        edit("save", "memo1", "--cue", "Indirect", fail=True)
        edit("retire", "memo1", "--close", "verbal", "--keep-topic", fail=True)
        assert state.read_bytes() == raw
        normal = h("status") + h("status", "memo1") + h("resume", "--evidence", fail=True) + start("compact")
        assert "Synonym" not in normal and "Separate detail" not in normal and "memo1" in normal
        assert "Synonym" in h("resume", "memo1", "--evidence", fail=True)
        no_open = """import sys
from pathlib import Path
sys.path.insert(0, sys.argv.pop(1))
import handoff
def guard(event, args):
    if event == 'open' and isinstance(args[0], str) and Path(args[0]).match('note-*.json'):
        raise AssertionError('opened a private body')
sys.addaudithook(guard)
sys.exit(handoff.main())
"""
        guarded = (*tool[:-1], "-c", no_open, str(scripts))
        assert "来源轮次 4" in call(*guarded, "status", "memo1")
        broken = (*tool[:-1], "-c", no_open.replace("sys.exit(handoff.main())",
                  "handoff.private_notes.discard = lambda note: None\n"
                  "try: sys.exit(handoff.main())\nexcept ValueError as exc: sys.exit(str(exc))"), str(scripts))
        assert "未通过本地清除复核" in call(*broken, "retire", "memo1", "--erase", "--base", base(), fail=True)
        assert slot.exists() and state.read_bytes() == raw
        assert "已复核指定对象" in call(*guarded, "retire", "memo1", "--erase", "--withdrawn", "--base", base())
        assert not slot.exists() and b"Synonym" not in state.read_bytes() and b"memo1" not in state.read_bytes()
        assert "Separate detail" in h("resume", "memo2", "--evidence", fail=True)
        edit("save", "old-note", "--cue", "Unclassified")
        edit("retire", "anonymous", "--withdrawn")
        masked = h("status") + h("resume", "old-note", "--evidence", fail=True)
        assert "隔离" in masked and "old-note" not in masked and "Unclassified" not in masked
        assert "Any pair" in masked and b"Unclassified" in state.read_bytes()
        assert "Separate detail" not in h("resume", "memo2", "--evidence", fail=True)
        edit("save", "old-note", "--rule", "Overwrite", fail=True)
        edit("restore", "memo2", "--independent")
        edit("retire", "anonymous", "--withdrawn")
        assert "Separate detail" in h("resume", "memo2", "--evidence", fail=True)
        edit("retire", "old-note", "--erase", "--withdrawn")
        edit("retire", "memo2", "--erase")
        erase_item("pack", "work")
        final = json.loads(state.read_bytes())
        assert "screened" not in final and final["format"] < 6 and final["cards"] == initial
        print("PASS revised decisions, pending corrections and private note lifecycle")

    def check_basis():
        initial = json.loads(state.read_bytes())["cards"]
        line = ("save", "billing")
        rule = ("--rule", "Use actual receipts")
        sources = ("--asked", "Settle on signed units", "--observed", "Prior sheet lists 18",
                   "--inferred", "Cap at 18")
        edit(*line, "--observed", "Only a sample", fail=True)
        edit(*line, "--temporary", "Private", "--asked", "Request", fail=True)
        edit(*line, *rule, *sources)
        first = state.read_bytes()
        record = json.loads(first)
        assert record["format"] == 8
        assert "Settle on signed units" not in h("status", "billing") + start()
        detail = h("resume", "billing", "--evidence", fail=True)
        assert all(v in detail for v in (*sources[1::2], "要求摘录", "现场描述", "智能体推断"))
        assert "现行用户判据" not in detail and "不证明用户确认" in detail
        for change in (("--rule", "CAP AT18"), ("--boundary", sources[3]),
                       ("--rule", "用户确认：Cap at 18。"), ("--rule", "Settle on time; Cap at 18."),
                       (*rule, "--asked", "用户确认：Prior sheet lists 18。"),
                       (*rule, "--asked", sources[5]), ("--rule", sources[5], "--asked", sources[1]),
                       ("--rule", "Limit 5", "--asked", "Read the file", "--inferred", "Limit 5"),
                       (*rule, "--clear-basis", *sources), (*rule, "--inferred", rule[1])):
            edit(*line, *change, fail=True)
        assert first == state.read_bytes()
        for invalid in (dict(approved=True), dict(observed={"text": "No date"}), dict(asked="\n")):
            record["cards"]["billing"]["basis"] = invalid
            state.write_bytes(json.dumps(record).encode())
            h("status", fail=True)
        state.write_bytes(first)
        edit(*line, "--cue", "Quarterly report")
        edit(*line, "--boundary", "Local only")
        edit(*line, *card)
        saved = h("resume", "billing", "--evidence")
        assert all(v in saved for v in sources[1::2])
        changed = project / "next-period.txt"
        changed.write_bytes(b"New period")
        edit(*line, *rule, *sources)
        stale = h("resume", "billing", "--evidence", fail=True)
        assert sources[1] in stale and "现场已变" in stale and all(v not in stale for v in sources[3::2])
        edit(*line, *card)
        assert sources[3] not in h("resume", "billing", "--evidence")
        changed.unlink()
        edit(*line, "--reported", "Workshop used 11")
        old = json.loads(state.read_bytes())
        assert old["format"] == 9 and old["cards"]["billing"]["boundary"] == "Local only"
        assert "Workshop used 11" not in h("status", "billing")
        changed.write_bytes(b"New period")
        detail = h("resume", "billing", "--evidence", fail=True)
        assert "Workshop used 11" in detail and sources[3] not in detail
        changed.unlink()
        edit(*line, "--reported", "Other proposal", "--boundary", "New authority", fail=True)
        edit(*line, "--rule", "Workshop used 11", fail=True)
        edit(*line, "--adopt-reported", "--rule", "Workshop used 11", fail=True)
        edit(*line, "--adopt-reported", "--rule", "Workshop used 11", "--asked", "Adopt that workshop amount")
        active = h("resume", "billing", "--evidence", fail=True)
        assert "采纳的口述" in active and "只计一次" in active
        edit(*line, "--adopt-reported", "--rule", "Recycled", "--asked", "Use it", fail=True)
        accepted = json.loads(state.read_bytes())["cards"]["billing"]
        assert accepted["basis"] == {"asked": "Adopt that workshop amount", "adopted": "Workshop used 11"}
        assert accepted["boundary"] == "Local only"
        edit(*line, *rule, *sources)
        edit(*line, *rule, "--conflict", "Include returns?")
        draft = h("resume", "billing", "--evidence", fail=True)
        assert "Include returns?" in draft and all(v not in draft for v in sources[1::2])
        edit(*line, "--settle", "verbal", "--rule", sources[5], fail=True)
        edit(*line, "--settle", "verbal", "--rule", sources[5], "--asked", "Please apply the cap of 18")
        after = json.loads(state.read_bytes())["cards"]["billing"]
        assert after["basis"] == {"asked": "Please apply the cap of 18"} and "next" not in after
        edit(*line, "--rule", sources[5], "--clear-basis")
        assert "Please apply" not in state.read_text(encoding="utf8")
        edit(*line, *rule, *sources)
        edit(*line, "--hold", "verbal")
        held = h("resume", "billing", "--evidence", fail=True) + h("status", "billing")
        assert all(v not in held for v in sources[1::2])
        erase_item("billing", "hold")
        assert json.loads(state.read_bytes())["cards"] == initial
        assert all(v not in state.read_text(encoding="utf8") for v in sources[1::2])
        print("PASS summaries, excerpts, descriptions and inferences stay separate")

    def check_choices():
        initial = json.loads(state.read_bytes())["cards"]
        edit("save", "west", "--rule", "Legacy criterion", "--boundary", "No dispatch")
        edit("save", "east", "--rule", "Pending option")
        edit("save", "west", "--rule", "Weekly total, region open", "--conflict", "Which region?")
        edit("save", "west", "--cue", "Source added")
        prior = state.read_bytes()
        assert "Weekly total" not in h("status", "west") + h("resume", "west", fail=True)
        draft = h("resume", "west", "--evidence", fail=True)
        assert "Weekly total" in draft and "禁止据此执行" in draft and "No dispatch" in draft
        assert "现行用户判据" not in draft and state.read_bytes() == prior
        edit("save", "west", "--conflict", "Which sample is current?")
        assert "Weekly total" not in h("resume", "west", "--evidence", fail=True)
        edit("save", "west", "--cue", "Unrelated update")
        edit("save", "west", "--rule", "Implicit revision")
        for view in (h("status", "west"), h("resume", "west", "--evidence", fail=True)):
            assert "Which sample" in view and "No dispatch" in view
            assert "Implicit revision" not in view and "Legacy criterion" not in view
        before = state.read_bytes()
        edit("retire", "west", fail=True)
        edit("save", "west", "--settle", "verbal", fail=True)
        edit("save", "east", "--rule", "Still unclear", "--supersede", "west", fail=True)
        edit("save", "west", "--rule", "Wrong", "--settle", "verbal", "--supersede", "timer", fail=True)
        assert before == state.read_bytes()
        edit("save", "west", "--settle", "verbal", "--rule", "Agreed criterion", "--supersede", "east")
        new = h("status", "west")
        assert "No dispatch" in new and "Agreed criterion" in new and "Which sample" not in new
        closed = h("resume", "east", "--evidence", fail=True)
        assert "排除" in closed and "Pending option" not in closed
        edit("save", "east", "--rule", "Obsolete", fail=True)
        erase_item("west", "scoped")
        erase_item("east", "closed", archived=True)
        assert json.loads(state.read_bytes())["cards"] == initial
        print("PASS pending choices, explicit settlement and atomic exclusion")

    check_disposition()
    check_interleaving()
    check_two_tasks()
    check_records()
    check_revisions()
    check_choices()
    check_basis()
    edit("retire", "timer")
    archived = state.read_bytes()
    msg = h("resume", "--evidence", fail=True)
    assert "最近移出 timer" in msg and "NEXT_CASE" not in msg and "progress.txt" in msg
    assert "最近移出" in h("resume", "timer", fail=True) and state.read_bytes() == archived
    git("checkout", "-q", "alt")
    assert "timer" not in h("status") and "timer" not in h("resume", fail=True)
    git("checkout", "-q", "main")
    edit("restore", "timer")
    assert "NEXT_CASE" in h("resume")
    print("PASS changed decision location and scoped archive without reactivation")

    ticket = base()
    def write(name):
        return subprocess.run([*tool, "save", name, *card, "--base", ticket],
                              env=env, cwd=project, capture_output=True, encoding="utf8")
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(write, ("alpha", "beta")))
    assert sorted(x.returncode for x in results) == [0, 1], results
    lost = next(x for x in results if x.returncode)
    assert "正在写入" in lost.stderr or "版本冲突" in lost.stderr, lost
    winner = "alpha" if results[0].returncode == 0 else "beta"
    assert "NEXT_CASE" not in h("resume", fail=True)
    assert "NEXT_CASE" in h("resume", winner)
    before_flag = base()
    edit("flag", "change", "--task", "timer", "--reason", "check correction")
    assert "待复核" in h("resume", "timer", fail=True)
    assert "NEXT_CASE" in h("resume", winner)
    edit("resolve", "change", "--ref", "missing.txt:1-1", fail=True)
    edit("resolve", "change", "--ref", "README.md:1-1")
    assert "NEXT_CASE" not in h("resume", "timer", fail=True)
    assert "NEXT_CASE" in h("resume", winner)
    edit("save", "timer", *card, "--uses", "rule")
    assert "版本冲突" in h("retire", winner, "--base", before_flag, fail=True)
    edit("retire", winner)
    assert "NEXT_CASE" in h("resume")
    edit("restore", winner)
    assert "NEXT_CASE" in h("resume", winner)
    print("PASS two real writers, task selection, review and retirement")

    wt = root / "wt"
    git("worktree", "add", "-q", "--detach", str(wt))
    assert "NEXT_CASE" not in h("resume", cwd=wt, fail=True)
    shutil.copytree(directory, wt / directory.name)
    assert "NEXT_CASE" not in h("resume", cwd=wt, fail=True)
    git("add", "-f", ".project-memory/state.json", cwd=wt)
    assert "NEXT_CASE" not in h("resume", cwd=wt, fail=True)
    assert "NEXT_CASE" in h("resume", "timer")
    print("PASS separate worktrees and copied/tracked state")

    name = "docs/guide.md"
    doc = project / name
    expected = h("inspect", name).split()[-1]
    args = ["--before", "First draft", "--after", "Checked", "--expected", expected]
    ticket = base()
    for bad in ("README.md", "docs/../README.md", "docs/sample.py", "docs/AGENTS.md"):
        h("edit", bad, *args, "--base", ticket, fail=True)
    h("edit", name, *args, "--base", ticket)
    assert doc.read_bytes() == b"Checked\r\nOther line\r\n"
    edit("edit", name, *args, fail=True)
    assert not git("diff", "--cached", "--name-only")
    assert git("diff", "--name-only") == name
    plan = h("plan").split()[-1]
    h("enable", "--approved", plan)
    git("checkout", "--", name)
    edit("edit", name, *args, fail=True)
    edit("pin", "rule", "--cue", "amended", "--ref", "progress.txt:1-1")
    assert "NEXT_CASE" not in h("resume", "timer", fail=True)
    edit("save", "timer", *card, fail=True)
    edit("save", "timer", *card, "--clear-uses")
    assert "关联约束" not in h("resume", "timer")
    assert "NEXT_CASE" in h("resume", winner)
    for i in range(130):
        (project / f"tmp-{i}").touch()
    assert "超过 128" in h("status")
    h("disable")
    for i in range(130):
        (project / f"tmp-{i}").unlink()
    assert not start()
    h("status", fail=True)
    assert not git("status", "--porcelain") and state.exists()
    print("PASS restricted edits, revocation and stop")


if __name__ == "__main__":
    verify(Path(__file__).resolve().parents[1] / "plugin/skills/project-memory/scripts")
