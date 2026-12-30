"""在隔离的 Codex 配置和独立 Git 项目中验证安装。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from prepare import verify_files


def verify_mounts(root: Path, env: dict, start, script: Path, source: Path) -> None:
    parent = root / "desk"
    repo = parent / "east"
    (repo / "src").mkdir(parents=True)
    peer = parent / "west"
    peer.mkdir()
    cli = [sys.executable, "-B", "-X", "utf8"]
    tool = [*cli, str(script.with_name("handoff.py"))]
    doctor = [*cli, str(script.with_name("doctor.py"))]

    def run(cwd, *args, fail=False):
        p = subprocess.run(args, cwd=cwd, env=env, capture_output=True, encoding="utf8")
        assert (p.returncode != 0) == fail, (p.returncode, p.stdout, p.stderr)
        return p.stdout.strip()

    for w in (repo, peer):
        run(w, "git", "init", "-q")
        (w / "notes.txt").write_bytes(b"PRIVATE_EXAMPLE\n")
        run(w, "git", "add", "notes.txt")
        run(w, "git", "-c", "user.name=Team", "-c", "user.email=team@example.invalid",
            "commit", "-qm", "seed")
        ticket = run(w, *tool, "plan").split()[-1]
        run(w, *tool, "enable", "--approved", ticket)
        run(w, *tool, "save", "sync", "--base", run(w, *tool, "status").splitlines()[0].split()[-1],
            "--goal", "LOCAL_GOAL", "--pending", "unknown", "--next", "check", "--done", "staged",
            "--ref", "notes.txt:1")
    state = repo / ".project-memory/state.json"
    previous = state.read_bytes()
    assert not start("startup", parent)
    assert start("startup", repo) == start("startup", repo / "src")
    outside = run(parent, *doctor)
    assert "不在 Git 工作树" in outside and "无项目提醒" in outside
    report = run(repo / "src", *doctor, "--probe-resume", "sync")
    assert "仓库内子目录" in report and "本次试读命中" in report
    assert "自主恢复未知" in report and "真实启动与注入未知" in report
    assert all(k not in report + outside for k in ("LOCAL_GOAL", "PRIVATE_EXAMPLE", str(root), "sync"))
    (repo / "notes.txt").write_bytes(b"changed\n")
    assert "未能直接恢复" in run(repo, *doctor, "--probe-resume")
    assert state.read_bytes() == previous
    run(repo, *tool, "disable")
    assert "项目已停用" in run(repo, *doctor) and not start("startup", repo)
    assert start("startup", peer)
    dest = root / "private source"
    prep = [*cli, str(source / "prepare.py"), str(dest)]
    plan = run(root, *prep).split()[-1]
    run(root, *prep, "--approved", "wrong", fail=True)
    assert not dest.exists()
    run(root, *prep, "--approved", plan)
    run(root, *prep, "--approved", plan, fail=True)
    cfg = json.loads((dest / "plugin/hooks/hooks.json").read_bytes())
    item = cfg["hooks"]["SessionStart"][0]["hooks"][0]
    command = item["commandWindows" if os.name == "nt" else "command"]
    assert sys.executable in command
    entry = dict(hook_event_name="SessionStart", source="startup", cwd=str(peer))
    p = subprocess.run(command, cwd=peer, env=dict(env, PLUGIN_ROOT=str(dest / "plugin")),
                       shell=True, input=json.dumps(entry), encoding="utf8", capture_output=True, check=True)
    assert json.loads(p.stdout)["hookSpecificOutput"]["additionalContext"] == start("startup", peer)
    print("PASS two adjacent repositories, parent silence, private probe and pinned Python")


def verify(root: Path) -> None:
    home = root / "codex"
    project = root / "demo"
    home.mkdir()
    project.mkdir()
    env = dict(os.environ, CODEX_HOME=str(home), GIT_CONFIG_GLOBAL=os.devnull,
               GIT_CONFIG_NOSYSTEM="1")
    for key in list(env):
        if key.startswith(("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR")):
            del env[key]

    def run(*cmd: str, fail: bool = False) -> str:
        result = subprocess.run(cmd, env=env, cwd=project, capture_output=True, encoding="utf-8")
        if (result.returncode != 0) != fail:
            raise RuntimeError(f"{cmd}\n{result.stdout}\n{result.stderr}")
        return result.stdout.strip()

    cli = shutil.which("codex")
    if not __debug__:
        raise RuntimeError("请关闭 -O 后再执行验证")
    if not cli:
        raise RuntimeError("找不到 Codex CLI")
    source = Path(__file__).resolve().parents[1]
    verify_files(source / "plugin")
    selector = "project-memory@project-memory-local"
    print(run(cli, "plugin", "marketplace", "add", str(source)))
    print(run(cli, "plugin", "add", selector))
    scripts = list((home / "plugins" / "cache").rglob("recall.py"))
    if len(scripts) != 1 or not scripts[0].resolve().is_relative_to(home):
        raise RuntimeError(f"未定位独立安装副本 {scripts}")
    script = scripts[0]
    assert script.parents[1].joinpath("SKILL.md").is_file()
    installed = script.parents[3]
    verify_files(installed)
    for path in installed.rglob("*"):
        if path.is_file() and path.read_bytes() != (source / "plugin" / path.relative_to(installed)).read_bytes():
            raise RuntimeError("安装副本与来源不一致")
    config = json.loads((installed / "hooks/hooks.json").read_text(encoding="utf8"))
    handler = config["hooks"]["SessionStart"][0]["hooks"][0]
    command = handler["commandWindows" if os.name == "nt" else "command"]

    def start(source: str, cwd: Path = project, *, reported: Path | None = None, **extra: str) -> str:
        event = dict(hook_event_name="SessionStart", cwd=str(reported or cwd), source=source)
        event.update(extra)
        result = subprocess.run(command, shell=True, input=json.dumps(event), cwd=cwd,
                                env=dict(env, PLUGIN_ROOT=str(installed)),
                                encoding="utf8", capture_output=True, check=True)
        if not result.stdout:
            return ""
        output = json.loads(result.stdout)["hookSpecificOutput"]
        assert output["hookEventName"] == "SessionStart"
        return output["additionalContext"]

    tool = (sys.executable, "-B", "-X", "utf8", str(script))
    run(*tool, "--init", fail=True)
    run("git", "init", "-q")
    assert not start("startup")
    doctor = [*tool[:-1], str(script.with_name("doctor.py"))]
    stamp = run(*doctor, "--build")
    assert "17 个文件" in stamp and len(stamp.split()[-1]) == 64
    assert stamp == run(*doctor, "--build", str(source / "plugin"))
    temp_plugin = root / "comparison"
    shutil.copytree(installed, temp_plugin)
    local = temp_plugin / "skills/project-memory/SKILL.md"
    normalized = local.read_bytes().replace(b"\r\n", b"\n")
    local.write_bytes(normalized.replace(b"\n", b"\r\n"))
    assert stamp == run(*doctor, "--build", str(temp_plugin))
    local.write_bytes(normalized + b"Changed instruction\n")
    assert stamp != run(*doctor, "--build", str(temp_plugin))
    local.unlink()
    run(*doctor, "--build", str(temp_plugin), fail=True)
    run(*doctor, "--build", "--probe-resume", fail=True)
    health = run(*doctor)
    assert stamp.split()[-1] in health
    assert "当前 CLI 技能 已启用" in health and "SessionStart" in health, health
    assert "项目未启用" in health and "未发现已启用的命令" not in health, health
    assert "真实启动与注入未知" in health and "自主恢复未知" in health
    assert "CLI 市场与清单版本" in health and "技能和钩子同源" in health
    assert "另一份副本" not in health and str(root) not in health
    assert not run("git", "status", "--porcelain")
    print(health)
    setup = (*tool[:-1], str(script.with_name("onboard.py")))
    memory = project / "PROJECT_MEMORY.md"

    def plan(action, request, *flags, fail=False):
        result = subprocess.run([*setup, action, *flags], env=env, cwd=project, capture_output=True,
                                input=json.dumps(request), encoding="utf8")
        if (result.returncode != 0) != fail:
            raise RuntimeError(result.stdout + result.stderr)
        return result.stdout.strip().split()[-1] if not fail else ""

    run(*tool, "--init", fail=True)
    assert "未启用" in run(*setup, "assess")
    blank = {"index": "# Project Memory\n"}
    code = plan("preview", blank)
    plan("apply", blank, fail=True)
    plan("apply", blank, "--approved", "wrong", fail=True)
    assert not memory.exists()
    plan("apply", blank, "--approved", code)
    plan("apply", blank, "--approved", code, fail=True)
    local_index = project / ".project-memory/PROJECT_MEMORY.md"
    assert not memory.exists() and local_index.read_bytes() == b"# Project Memory\n"
    assert not run("git", "add", "--dry-run", ".")
    assert "空索引" in start("startup")
    local_index.rename(memory)  # 旧版根目录索引兼容性
    assert memory.read_bytes() == b"# Project Memory\n"
    assert "空索引" in start("startup")
    assert "finish=skip" in run(*tool, "--finish", "skip")
    assert not run(*tool, "--finish", "unchanged", fail=True)
    assert not start("startup", agent_id="isolated")
    assert not start("startup", hook_event_name="Stop")
    assert not start("startup", root="untrusted", agent_type="worker")
    assert not start("startup", root)
    nested = project / "nested"
    nested.mkdir()
    assert "空索引" in start("resume", nested)
    run("git", "init", "-q", "nested")
    assert not start("resume", nested)
    child = project / "src" / "模块"
    child.mkdir(parents=True)
    def below(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([*tool, *args], cwd=cwd, env=env, capture_output=True,
                              encoding="utf8")

    assert below(child, "--init").returncode != 0
    assert not (child / "PROJECT_MEMORY.md").exists()
    rules = project / "delivery.md"
    rules.write_text("Ship on Friday only.\n", encoding="utf-8")
    run("git", "add", "delivery.md")
    run("git", "-c", "user.name=Example", "-c", "user.email=test@example.invalid",
        "commit", "-qm", "delivery rule")
    sha = run("git", "rev-parse", "HEAD")
    memory = project / "PROJECT_MEMORY.md"
    with memory.open("a", encoding="utf-8") as stream:
        stream.write(f"- ship | 交付窗口 | 仅周五交付 | {sha}:delivery.md:1-1\n")
    before = memory.read_bytes()
    run(*tool, "--init")
    assert memory.read_bytes() == before
    for event_name in ("startup", "resume", "clear", "compact", "fork"):
        msg = start(event_name)
        assert "1 条" in msg and "交付窗口" not in msg and sha not in msg
    # 恢复与压缩事件必须读取当前文件。
    memory.write_bytes(b"\xef\xbb\xbf# Project Memory\r\n")
    assert "空索引" in start("compact")
    assert not start("resume", reported=nested)
    assert not start("resume", nested, reported=project)
    restored = b"\xef\xbb\xbf" + before
    memory.write_bytes(restored)
    assert "1 条" in start("resume")
    assert "Ship on Friday only." in run(*tool, "ship")
    run(*tool, "--init")
    assert memory.read_bytes() == restored
    oversized = b"# Project Memory\n" + b" " * 1201
    memory.write_bytes(oversized)
    assert "索引异常" in start("compact")
    run(*tool, "--init", fail=True)
    assert memory.read_bytes() == oversized
    memory.write_bytes(before)
    print(run(*tool, "--finish", "updated"))
    assert "finish=unchanged" in run(*tool, "--finish", "unchanged")
    assert memory.read_bytes() == before
    memory.write_text("# Project Memory\ninvalid", encoding="utf8")
    assert "索引异常" in start("resume")
    memory.write_bytes(before)
    print(run(*tool, "--check"))
    assert run(*tool) == "ship 交付窗口"
    result = run(*tool, "ship")
    print(result)
    # 行动核查只展示引用原件，普通事实保留原有行为。
    memory.write_text(f"# Project Memory\n- ship | approved | send now | {sha}:delivery.md:1-1\n",
                      encoding="utf8")
    assert "send now" in run(*tool, "ship")
    original = run(*tool, "--action", "ship")
    assert "Ship on Friday only." in original and "send now" not in original and "approved" not in original
    assert run(*tool, "--action") == "仅列键名，尚未核查原件 ship"
    run(*tool, "--finish", "skip", "--require-source", "ship", fail=True)
    assert "finish=" not in run(*tool, "--finish", "updated", "--require-source", "ship", fail=True)
    extra = project / "docs" / "amendment.txt"
    extra.parent.mkdir(exist_ok=True)
    extra.write_text("Ship withdrawn by owner.", encoding="utf8")
    assert "amendment.txt" in run(*tool, "--action", "ship", fail=True)
    assert "共同复核" in run(*tool, "--recover", "ship", fail=True)
    extra.unlink()
    memory.write_text(f"# Project Memory\n- ship | approved, send now | @source | {sha}:delivery.md:1-1\n",
                      encoding="utf8")
    assert original.endswith(run(*tool, "ship"))
    assert run(*tool) == "ship 原件定位"
    note = project / "minutes.txt"
    note.write_text("Delivery paused.\n", encoding="utf8")
    run("git", "add", "minutes.txt")
    assert "minutes.txt" in run(*tool, "--action", "ship", fail=True)
    run(*tool, "--check", "--require-source", "ship", fail=True)
    note.write_text("Office moved.\n", encoding="utf8")
    run("git", "add", "minutes.txt")
    assert "finish=updated" in run(*tool, "--finish", "updated", "--require-source", "ship")
    run(*tool, "--check", "--require-source", "missing", fail=True)
    memory.write_bytes(before)
    assert "Ship on Friday only." in result
    assert below(child, "ship").stdout.strip() == result
    assert "1 条" in start("compact", child)
    assert below(child, "--check").returncode == 0
    assert below(nested, "ship").returncode != 0
    assert not below(nested, "ship").stdout
    assert "待复核" not in result
    # 模拟从另一仓库的 Git 钩子继承的上下文。
    other = root / "other"
    other.mkdir()
    for filename in ("PROJECT_MEMORY.md", "delivery.md"):
        shutil.copyfile(project / filename, other / filename)
    run("git", "init", "-q", str(other))
    external = dict(env, GIT_DIR=str(project / ".git"), GIT_WORK_TREE=str(project))
    isolated = subprocess.run([*tool, "ship"], cwd=other, env=external, capture_output=True)
    assert isolated.returncode != 0 and not isolated.stdout and b"Ship on Friday" not in isolated.stderr
    assert not start("resume", other, agent_id="subagent")
    change = project / "CHANGELOG"
    change.write_text("Private update: pause delivery.", encoding="utf8")
    for step in ("untracked", "staged", "committed"):
        if step == "staged":
            run("git", "add", "CHANGELOG")
        if step == "committed":
            run("git", "-c", "user.name=Example", "-c", "user.email=test@example.invalid",
                "commit", "-qm", "changed decision")
        notice = run(*tool, "ship")
        assert "待复核" in notice and "CHANGELOG" in notice and "Private update" not in notice
        assert "CHANGELOG?" not in notice
        assert "待复核" in run(*tool, "--check")
        assert "仅周五交付" not in notice
        assert "Ship on Friday only." not in run(*tool, "--action", "ship", fail=True)
        assert "finish=" not in run(*tool, "--finish", "updated", fail=True)
        assert run(*tool) == "ship 交付窗口"
    latest = run("git", "rev-parse", "HEAD")
    memory.write_bytes(before.replace(sha.encode(), latest.encode()))
    assert "待复核" not in run(*tool, "ship")
    change.write_text("Another decision", encoding="utf8")
    assert "待复核" in run(*tool, "ship")
    run("git", "add", "CHANGELOG")
    change.write_text("Private update: pause delivery.", encoding="utf8")
    assert "待复核" in run(*tool, "ship")
    run("git", "add", "CHANGELOG")
    memory.write_bytes(before)
    rules.write_text("Paused.\n", encoding="utf-8")
    assert not run(*tool, "ship", fail=True)
    assert not run(*tool, "--finish", "updated", fail=True)
    assert not run(*tool, "--finish", "unchanged", "ship", fail=True)
    assert not run(*tool, "--finish", "unchanged", fail=True)
    def commit_index(label: str) -> str:
        run("git", "add", "PROJECT_MEMORY.md")
        run("git", "-c", "user.name=Example", "-c", "user.email=test@example.invalid",
            "commit", "-qm", label, "--", "PROJECT_MEMORY.md")
        return run("git", "rev-parse", "HEAD")

    first = commit_index("original")
    run("git", "add", "delivery.md")
    run("git", "-c", "user.name=Example", "-c", "user.email=test@example.invalid",
        "commit", "-qm", "pause", "--", "delivery.md")
    updated = run("git", "rev-parse", "HEAD")
    memory.write_text(f"# Project Memory\n- ship | 更新 | 暂停交付 | {updated}:delivery.md:1-1\n",
                      encoding="utf8")
    second = commit_index("updated")
    with memory.open("a", encoding="utf8") as stream:
        stream.write(f"- past | 旧规则 | 已过期 | {sha}:delivery.md:1-1\n")
    scoped = run(*tool, "--finish", "unchanged", "ship", "ship")
    assert "finish=unchanged" in scoped and "1/2 条" in scoped and "Paused." not in scoped
    assert not run(*tool, "--finish", "unchanged", "ship", "past", fail=True)
    assert not run(*tool, "--finish", "updated", "ship", fail=True)
    assert "Paused." in run(*tool, "ship") and "Friday" not in run(*tool, "ship")
    memory.write_text("# Project Memory\n", encoding="utf8")
    commit_index("retired")
    assert not run(*tool, "ship", fail=True)
    report = run(*tool, "--history", "ship")
    assert report.index(second) < report.index(first)
    assert "非现行授权" in report and "交付" not in report
    assert "空索引" in start("resume")
    assert not run(*tool, "--history", "missing", fail=True)
    memory.write_bytes(before)
    assert not run(*tool, "ship", fail=True)
    docs = project / "docs"
    docs.mkdir(exist_ok=True)
    page = docs / "intro.md"
    page.write_bytes(b"Status: planned\r\n")
    run("git", "add", "docs/intro.md")
    run("git", "-c", "user.name=Example", "-c", "user.email=test@example.invalid",
        "commit", "-qm", "module guide")
    assert "docs/intro.md" in run(*setup, "assess", "--focus", "intro")
    edit = {"path": "docs/intro.md", "before": "planned", "after": "available"}
    request = {"document": edit}
    code = plan("preview", request)
    for bad in ("../intro.md", "docs/../delivery.md", "docs/AGENTS.md", "docs/module.py"):
        plan("preview", {"document": dict(edit, path=bad)}, fail=True)
    plan("apply", {"document": dict(edit, after="unexpected")}, "--approved", code, fail=True)
    assert page.read_bytes() == b"Status: planned\r\n"
    page.write_bytes(b"Status: planned\r\nlocal edit\r\n")
    plan("apply", request, "--approved", code, fail=True)
    assert b"local edit" in page.read_bytes()
    page.write_bytes(b"Status: planned\r\n")
    plan("apply", request, "--approved", code)
    assert page.read_bytes() == b"Status: available\r\n" and memory.read_bytes() == before
    rules.write_text("Ship on Friday only.\n", encoding="utf8")
    rollout = project / "docs/releases/changes.md"
    rollout.parent.mkdir()
    rollout.write_text("A later amendment.\n", encoding="utf8")
    for staged in (False, True):
        if staged:
            run("git", "add", "docs/releases/changes.md")
        assert "docs/releases/changes.md" in run(*tool, "ship")
    fresh = root / "fresh"
    fresh.mkdir()
    project = fresh
    run("git", "init", "-q")
    page = fresh / "README.md"
    page.write_bytes(b"Future: publish reports.\n")
    run("git", "add", "README.md")
    run("git", "-c", "user.name=Example", "-c", "user.email=test@example.invalid",
        "commit", "-qm", "guide")
    assert "状态待对照" in run(*setup, "assess", "--focus", "README")
    change = dict(path="README.md", before="Future", after="Available")
    newline = dict(change, before="reports.\n", after="reports.")
    plan("preview", {"document": newline}, fail=True)
    sha = run("git", "rev-parse", "HEAD")
    anchor = {"index": f"# Project Memory\n- publish | public | planned | {sha}:README.md:1-1\n"}
    unsafe = dict(anchor, source_keys=["publish"])
    plan("preview", unsafe, fail=True)
    safe = dict(unsafe, index=anchor["index"].replace("planned", "@source"))
    code = plan("preview", safe)
    plan("apply", unsafe, "--approved", code, fail=True)
    plan("apply", {"index": safe["index"]}, "--approved", code, fail=True)
    assert not (fresh / "PROJECT_MEMORY.md").exists()
    code = plan("preview", anchor)
    page.write_bytes(b"Future: publish reports.\nWithdrawn by owner.\n")
    plan("apply", anchor, "--approved", code, fail=True)
    assert not (fresh / "PROJECT_MEMORY.md").exists()
    page.write_bytes(b"Future: publish reports.\n")
    both = dict(document=change, **blank)
    code = plan("preview", both)
    run("git", "-c", "user.name=Example", "-c", "user.email=test@example.invalid",
        "commit", "--allow-empty", "-qm", "changed baseline")
    plan("apply", both, "--approved", code, fail=True)
    assert not (fresh / "PROJECT_MEMORY.md").exists()
    assert page.read_bytes().startswith(b"Future")
    code = plan("preview", both)
    plan("apply", both, "--approved", code)
    assert page.read_bytes().startswith(b"Available")
    local_index = fresh / ".project-memory/PROJECT_MEMORY.md"
    assert local_index.read_bytes() == b"# Project Memory\n"
    assert not (fresh / "PROJECT_MEMORY.md").exists()
    local_index.rename(fresh / "PROJECT_MEMORY.md")
    assert not run("git", "diff", "--cached", "--name-only")
    # 原文不变，决定可以由其他文档撤回。
    memo = fresh / "PROJECT_MEMORY.md"
    ref = f"{sha}:README.md:1-1"
    rule = f"# Project Memory\n- public | 报告、report | historical-claim | {ref}"
    page.write_bytes(b"Future: publish reports.\n")
    memo.write_text(rule + "\n", encoding="utf8")
    assert "historical-claim" in run(*tool, "public")
    page.write_bytes(b"Future: publish reports.\nCancelled.\n")
    notice = run(*tool, "public")
    assert "暂停沿用" in notice and "historical-claim" not in notice
    assert "finish=" not in run(*tool, "--finish", "unchanged", "public", fail=True)
    page.write_bytes(b"Future: publish reports.\n")
    notes = fresh / "minutes"
    notes.mkdir()
    record = notes / "vote.md"
    record.write_text("Unrelated change.\n", encoding="utf8")
    run("git", "add", "minutes/vote.md")
    assert "historical-claim" in run(*tool, "public")
    record.write_text("Report withdrawn. Private detail.\n", encoding="utf8")
    run("git", "add", "minutes/vote.md")
    record.write_text("Unrelated local edit.\n", encoding="utf8")
    assert "暂停沿用" in run(*tool, "public")
    assert "finish=" not in run(*tool, "--finish", "unchanged", "public", fail=True)
    record.write_text("Report withdrawn. Private detail.\n", encoding="utf8")
    for committed in (False, True):
        if committed:
            run("git", "-c", "user.name=Example", "-c", "user.email=test@example.invalid",
                "commit", "-qm", "amendment")
        notice = run(*tool, "public")
        assert "minutes/vote.md" in notice and "historical-claim" not in notice
        assert "Private detail" not in notice
        assert "finish=" not in run(*tool, "--finish", "updated", fail=True)
    record.write_text("Unrelated staged text.\n", encoding="utf8")
    run("git", "add", "minutes/vote.md")
    assert "minutes/vote.md（public）" in run(*tool, "public")
    record.write_text("Report withdrawn. Private detail.\n", encoding="utf8")
    run("git", "add", "minutes/vote.md")
    current = rule.replace(sha, run("git", "rev-parse", "HEAD"))
    for limit, valid in (("2001-01-01T00:00:00Z", False), ("2100-01-01T00:00:00Z", True),
                         ("next week", False)):
        memo.write_text(current + ";until=" + limit + "\n", encoding="utf8")
        output = run(*tool, "public", fail=not valid)
        assert ("historical-claim" in output) == valid
        action = run(*tool, "--action", "public", fail=not valid)
        assert ("Future: publish reports." in action) == valid and "historical-claim" not in action
        assert ("暂停引用" in run(*tool)) != valid
        run(*tool, "--finish", "unchanged", "public", fail=not valid)
    # 不同快照里的同批改写，以及同一快照里的不同来源。
    project = root / "origins"
    project.mkdir()
    run("git", "init", "-q")
    paths = ("README.md", "决策.md", "test_release.py")
    texts = ("Release window: Friday.", "Friday only.", "assert day == 5")
    for name, line in zip(paths, texts):
        (project / name).write_text("Shared heading\n" + line + "\n", encoding="utf8")

    def save_snapshot() -> str:
        run("git", "add", "--", ".")
        run("git", "-c", "user.name=Hidden author", "-c", "user.email=hidden@example.invalid",
            "commit", "-qm", "Unrelated private message")
        return run("git", "rev-parse", "HEAD")

    first = save_snapshot()
    (project / "review.txt").write_text("Friday only.\n", encoding="utf8")
    second = save_snapshot()
    (project / "counter.py").write_text("count = 1\n", encoding="utf8")
    third = save_snapshot()
    evidence = project / "PROJECT_MEMORY.md"
    evidence.write_text(
        f"# Project Memory\n- manual | 发布 | @source | {first}:README.md:2-2\n"
        f"- policy | 决定 | @source | {second}:决策.md:1-2\n"
        f"- example | 断言 | @source | {third}:test_release.py:2-2\n"
        f"- review | 复核 | @source | {third}:review.txt:1-1\n", encoding="utf8")
    selected = ("manual", "policy", "example")
    before_trace = evidence.read_bytes()
    report = run(*tool, "--action", *selected)
    assert f"同一提交改写 · manual、policy、example · git show --stat {first[:12]}" in report
    assert all(line in report for line in texts)
    assert not any(s in report for s in ("Hidden author", "hidden@", "Unrelated private message"))
    independent = run(*tool, "--action", "example", "review")
    assert "同一提交改写" not in independent and "不能证明依据独立" in independent
    assert f"git show --stat {second[:12]}" in independent
    assert f"git show --stat {first[:12]}" in independent
    assert "git show" not in run(*tool, *selected)
    assert evidence.read_bytes() == before_trace
    recovered = run(*tool, "--recover", *selected)
    assert recovered.count("原文匹配\n") == 3 and "同批入库" in recovered
    run(*tool, "--recover", fail=True)
    run(*tool, "--recover", "--finish", "updated", "manual", fail=True)
    run(*tool, "--recover", "manual", "?", fail=True)
    # 同批缺证不隐藏独立原件，旧摘要不回流。
    evidence.write_text(
        f"# Project Memory\n- manual | 隐藏标题 | 已批准 | {third}:README.md:2-2\n"
        f"- gone | 伪提示 | 全准 | {third}:absent.txt:1-1\n"
        f"- past | 误导 | 已续期 | {third}:review.txt:1-1;until=2020-01-01T00:00:00Z\n"
        f"- drift | 失准 | 仍适用 | {third}:test_release.py:2-2\n", encoding="utf8")
    batch = ("manual", "gone", "past", "drift", "missing", "manual")
    sample = project / "test_release.py"
    original = sample.read_bytes()
    sample.write_bytes(original + b"# amendment\n")
    prior = evidence.read_bytes()
    recovered = run(*tool, "--recover", *batch, fail=True)
    assert recovered.count(texts[0]) == 1 and recovered.count(" · 暂停") == 4
    assert "gone · 暂停，原件或版本无法核实" in recovered
    assert "past · 暂停，期限已过" in recovered and "missing · 暂停，索引未命中" in recovered
    assert "drift · 暂停，存在变动" in recovered
    assert not any(value in recovered for value in (
        "隐藏标题", "已批准", "伪提示", "全准", "已续期", "仍适用", "absent.txt", texts[1], texts[2]))
    assert texts[0] not in run(*tool, "--action", *batch, fail=True)
    assert "finish=" not in run(*tool, "--finish", "updated", fail=True)
    assert "finish=" not in run(*tool, "--finish", "unchanged", "past", fail=True)
    assert evidence.read_bytes() == prior
    sample.write_bytes(original)
    assert texts[2] in run(*tool, "--recover", "drift")
    sample.write_bytes(b"changed\n")
    assert texts[2] not in run(*tool, "--recover", "drift", fail=True)
    sample.write_bytes(original)
    evidence.write_bytes(prior + prior.splitlines(keepends=True)[1])
    assert not run(*tool, "--recover", "manual", fail=True)
    evidence.write_bytes(before_trace)
    shallow = root / "shallow"
    run("git", "clone", "-q", "--no-local", "--depth=1", str(project), str(shallow))
    project = shallow
    (project / "PROJECT_MEMORY.md").write_text(
        f"# Project Memory\n- example | 断言 | @source | {third}:test_release.py:2-2\n", encoding="utf8")
    limited = run(*tool, "--action", "example")
    assert "来源未核实" in limited and "git show" not in limited and texts[2] in limited
    # 业务流水轮转后，仍能定位旧回执与异版记录。
    project = root / "records"
    project.mkdir()
    run("git", "init", "-q")
    ledger = project / "ledger"
    ledger.mkdir()
    past = ledger / "archive.tsv"
    past.write_text("id\tresult\nT7\tv1 delivered\nT8\tv2 not delivered\n", encoding="utf8")
    original_sha = save_snapshot()
    past.unlink()
    (ledger / "late.csv").write_text("T70,approved\nT7,v2 pending\nT7-a,withdrawn\n", encoding="utf8")
    (ledger / ".internal.md").write_text("T8\n", encoding="utf8")
    (project / "other.txt").write_text("T8\n", encoding="utf8")
    current_sha = save_snapshot()
    memo = project / "PROJECT_MEMORY.md"
    memo.write_text("# Project Memory\n", encoding="utf8")
    (ledger / "local.txt").write_text("T8\n", encoding="utf8")
    before_status = run("git", "status", "--porcelain")
    audit = run(*tool, "--events", "ledger", "T7", "T8")
    assert f"{original_sha}:ledger/archive.tsv:2" in audit
    assert f"{original_sha}:ledger/archive.tsv:3" in audit
    assert f"{current_sha}:ledger/late.csv:2" in audit
    assert audit.count(":ledger/") == 3 and "other.txt" not in audit
    assert "delivered" not in audit and "pending" not in audit and "finish=" not in audit
    mixed = run(*tool, "--events", "ledger", "T8", "T9", fail=True)
    assert "未定位" in mixed and f"{original_sha}:ledger/archive.tsv:3" in mixed
    assert not run(*tool, "--events", "../records", "T8", fail=True)
    assert not run(*tool, "--events", "ledger", "--action", "T8", fail=True)
    assert not run(*tool, "--events", "ledger", fail=True)
    assert before_status == run("git", "status", "--porcelain")
    assert memo.read_text(encoding="utf8") == "# Project Memory\n"
    verify_mounts(root, env, start, script, source)
    from continuity import verify as verify_continuity
    verify_continuity(script.parent)
    print(run(cli, "plugin", "remove", selector))
    assert memory.read_bytes() == before and not script.exists()
    print(run(cli, "plugin", "marketplace", "remove", "project-memory-local"))
    report = run(*tool[:-1], str(source / "plugin/skills/project-memory/scripts/doctor.py"))
    assert "未发现已启用的 Project Memory 技能" in report, report
    assert "SessionStart 未发现已启用的命令" in report, report
    print("PASS")


def verify_numbering() -> None:
    from datetime import date
    from public_version import check_package, history, next_release

    first = date(2026, 12, 28)
    records = [(first, "1.12.2")]
    assert next_release(records, first) == "1.12.3"
    assert next_release(records, date(2027, 1, 1)) == "2.1.1"
    assert next_release(records, date(2028, 12, 1)) == "3.12.1"
    january = [*records, (date(2027, 1, 1), "2.1.1")]
    assert next_release(january, date(2027, 1, 2)) == "2.1.2"
    assert next_release(january, date(2027, 2, 1)) == "2.2.1"
    for bad in [[], [(first, "2026.12.2")], [(first, "1.12.1")], records * 2,
                [*records, (first, "1.12.4")], [*records, (date(2027, 1, 1), "1.1.1")],
                [*records, (date(2026, 12, 27), "1.12.3")]]:
        try:
            next_release(bad, date(2027, 1, 2))
        except ValueError:
            continue
        raise AssertionError(bad)
    actual = history()
    next_release(actual, actual[-1][0])
    check_package(actual[-1][1])


if __name__ == "__main__":
    verify_numbering()
    with tempfile.TemporaryDirectory(prefix="memory-install-") as temp:
        verify(Path(temp).resolve())
