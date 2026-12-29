"""固定的宿主入口，每次调用按工作树核对版本。"""

from __future__ import annotations

from contextlib import contextmanager
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys

from bindings import GATEWAY, SELECTOR, Project, gateway_id, installed_gateway, load_scripts, physical
from bundles import Blocked, Engine, SCRIPTS, read, record, require


PYTHON = [sys.executable, "-I", "-B", "-X", "utf8"]
ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError,
          RecursionError, RuntimeError, subprocess.SubprocessError)
RUN = ("import runpy,sys;from pathlib import Path;sys.path.insert(0,sys.argv.pop(1));"
       "from bindings import load_scripts;load_scripts(Path(sys.argv.pop(1)));sys.argv.pop(0);"
       "runpy.run_path(sys.argv[0],run_name='__main__')")


def launch(engine: Engine, script: Path) -> list[str]:
    return [*PYTHON, "-c", RUN, str(GATEWAY / SCRIPTS), str(engine.folder / SCRIPTS), str(script)]


@contextmanager
def selected():
    project = Project.here()
    require(project.choice() is not None, "当前工作树未固定版本，请负责人先预览 pin")
    with project.lease():
        choice = project.choice()
        if choice is None or project != Project.here():
            raise Blocked("工作树已变化，请重新核对")
        require(GATEWAY == installed_gateway() and choice.gateway == gateway_id(),
                "入口与固定记录不符，请检查安装")
        choice.current.verify()
        before = Path.cwd()
        try:
            os.chdir(physical(before))
            yield choice.current
        finally:
            os.chdir(before)


def environment(engine: Engine) -> dict:
    return dict(os.environ, PLUGIN_ROOT=str(engine.folder))


def diagnostic(engine: Engine, args: list[str]) -> int:
    """引擎和常驻入口分别核查，避免将二者误报为同版的不同副本。"""
    import argparse

    parser = argparse.ArgumentParser(prog="doctor.py", allow_abbrev=False)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--build", action="store_true")
    options.add_argument("--probe-resume", nargs="?", const="")
    flags = parser.parse_args(args)
    print("所选版本", engine.version, "· SHA-256", engine.digest)
    if flags.build:
        return 0
    load_scripts(engine.folder / SCRIPTS)
    doctor = importlib.import_module("doctor")
    require(doctor.__file__ and Path(doctor.__file__).resolve() == engine.folder / SCRIPTS / "doctor.py",
            "诊断模块来源不符")

    doctor.project(Path.cwd(), flags.probe_resume)
    # 旧引擎也应检查实际安装的固定入口。
    setattr(doctor, "PLUGIN", SELECTOR)
    skills, hooks = doctor.inspect_host(Path.cwd())
    skill = GATEWAY / SCRIPTS.parent / "SKILL.md"
    hook = GATEWAY / "hooks/hooks.json"
    active = [h for h in hooks if h.get("enabled") and h.get("eventName") == "sessionStart"]
    require(len(skills) == 1 and skills[0].get("enabled")
            and Path(skills[0]["path"]).resolve() == skill and len(active) == 1
            and Path(active[0]["sourcePath"]).resolve() == hook, "当前 CLI 的技能或钩子与入口不符")
    print("当前 CLI 已发现同一入口的技能与启动钩子。信任状态", active[0].get("trustStatus", "未知"))
    print("真实会话注入与自主恢复仍须分别验证。")
    return 0


def dispatch(command: str, args: list[str]) -> int:
    try:
        with selected() as engine:
            if command == "doctor":
                return diagnostic(engine, args)
            require(command in ("handoff", "onboard", "recall"), "入口无效")
            if command == "handoff" and args == ["--guide"]:
                print(read(engine.folder / SCRIPTS.parent / "SKILL.md").decode())
                return 0
            scripts = engine.folder / SCRIPTS
            return subprocess.run(
                [*launch(engine, scripts / (command + ".py")), *args],
                env=environment(engine),
            ).returncode
    except Blocked as error:
        print("入口未放行 ·", error, file=sys.stderr)
    except ERRORS:
        print("无法确认工作树、已固定版本或宿主状态，请负责人核对。", file=sys.stderr)
    return 2


def startup() -> None:
    """只转交启动所需的三个字段。无匹配时静默。"""
    event = record(sys.stdin.buffer.readline(1024 * 1024))
    cwd, source = event.get("cwd"), event.get("source")
    if (event.get("hook_event_name") != "SessionStart" or event.get("agent_id") or event.get("agent_type")
            or source not in ("startup", "resume", "clear", "compact", "fork")
            or not isinstance(cwd, str) or Path(cwd) != Path.cwd() or Path(cwd).resolve() != Path.cwd()
            or not Path(cwd).samefile(Path.cwd())):
        return
    with selected() as engine:
        request = dict(hook_event_name="SessionStart", source=source, cwd=str(Path.cwd()))
        result = subprocess.run(
            launch(engine, engine.folder / "hooks/start.py"), env=environment(engine),
            input=json.dumps(request).encode(), capture_output=True, timeout=3,
        )
        if result.returncode or not result.stdout or len(result.stdout) > 65536:
            return
        data = record(result.stdout)["hookSpecificOutput"]
        hint = data["additionalContext"]
        if data["hookEventName"] == "SessionStart" and isinstance(hint, str) and hint:
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "SessionStart", "additionalContext": f"Project Memory {engine.version}。{hint}",
            }}))
