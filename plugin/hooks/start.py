"""Codex 事件适配。仅向当前项目发送固定提示。"""
import json
from pathlib import Path
import subprocess
import sys


def main() -> None:
    event = json.loads(sys.stdin.buffer.readline(1024 * 1024))
    if not isinstance(event, dict) or event.get("hook_event_name") != "SessionStart":
        return
    if event.get("source") not in ("startup", "resume", "clear", "compact", "fork"):
        return
    if event.get("agent_id") or event.get("agent_type"):
        return
    cwd = event.get("cwd")
    if (not isinstance(cwd, str) or not Path(cwd).is_absolute() or Path(cwd) != Path.cwd()
            or Path(cwd).resolve() != Path.cwd()):
        return
    scripts = Path(__file__).resolve().parents[1] / "skills/project-memory/scripts"
    sys.path.insert(0, str(scripts))
    import host
    hint = host.hint(Path.cwd(), compact=event.get("source") == "compact")
    if hint:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "SessionStart", "additionalContext": hint,
        }}))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, subprocess.SubprocessError):
        pass
