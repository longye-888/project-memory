"""用当前解释器制作独立的本机安装源，不安装或修改宿主。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys


def verify_files(folder: Path) -> None:
    """拒绝额外文件、缺失组件和外链。"""
    expected = {
        ".codex-plugin/plugin.json", "hooks/hooks.json", "hooks/start.py",
        "skills/project-memory/SKILL.md", "skills/project-memory/scripts/recall.py",
        "skills/project-memory/scripts/onboard.py", "skills/project-memory/scripts/doctor.py",
        "skills/project-memory/scripts/private_notes.py", "skills/project-memory/scripts/basis.py",
        "skills/project-memory/scripts/lifecycle.py", "skills/project-memory/scripts/host.py",
        "skills/project-memory/scripts/workspace.py", "skills/project-memory/scripts/handoff.py",
        "skills/project-memory/scripts/git_scope.py", "skills/project-memory/scripts/directory_id.py",
        "skills/project-memory/scripts/references.py", "skills/project-memory/scripts/amendments.py",
    }
    items = list(folder.rglob("*"))
    actual = {item.relative_to(folder).as_posix() for item in items if item.is_file()}
    if folder.is_symlink() or any(
        item.is_symlink() or not item.resolve().is_relative_to(folder.resolve()) for item in items
    ):
        raise RuntimeError("插件目录中存在链接，暂停安装")
    if actual != expected:
        raise RuntimeError(f"安装清单不符，多出 {len(actual - expected)} 项，缺少 {len(expected - actual)} 项")


def prepare(destination: Path, approved: str | None) -> None:
    root = Path(__file__).resolve().parent
    plugin = root / "plugin"
    verify_files(plugin)
    destination = destination.absolute()
    interpreter = Path(sys.executable)
    if (not interpreter.is_absolute() or not interpreter.is_file()
            or not re.fullmatch(r"[\w .()/\\:+-]+", str(interpreter))):
        raise ValueError("请使用路径中无特殊命令字符的 Python 3.10+")
    if (destination.is_relative_to(root) or destination.exists() or destination.is_symlink()
            or not destination.parent.is_dir() or destination.resolve() != destination):
        raise ValueError("请在源码外指定尚不存在的直接子目录")
    if any((p / ".git").exists() for p in destination.parents):
        raise ValueError("本机安装源包含解释器路径，请放在 Git 工作树之外")
    market = root / ".agents/plugins/marketplace.json"
    if not market.is_file() or market.resolve() != market:
        raise ValueError("缺少本地市场清单")
    files = {p.relative_to(root): p.read_bytes() for p in [market, *plugin.rglob("*")] if p.is_file()}
    path = Path("plugin/hooks/hooks.json")
    config = json.loads(files[path])
    command = config["hooks"]["SessionStart"][0]["hooks"][0]
    name, start = ("commandWindows", "python ") if os.name == "nt" else ("command", "python3 ")
    if not command[name].startswith(start + "-I -B -X utf8 "):
        raise ValueError("请使用未定制的原始插件源码")
    command[name] = f'"{interpreter}" ' + command[name][len(start):]
    files[path] = (json.dumps(config, ensure_ascii=False, indent=2) + "\n").encode()
    plan = [str(destination), [(str(k), hashlib.sha256(v).hexdigest()) for k, v in sorted(files.items())]]
    token = hashlib.sha256(json.dumps(plan).encode()).hexdigest()[:20]
    if approved is None:
        print("新建本机安装源，保留当前 Python 的绝对路径，不修改 PATH 或当前安装。")
        print("解释器", interpreter.name, "版本", sys.version.split()[0], "计划编号", token)
        return
    if approved != token:
        raise ValueError("计划已变化，请重新预览")
    destination.mkdir(mode=0o700)
    for rel, raw in files.items():
        target = destination / rel
        target.parent.mkdir(exist_ok=True, parents=True)
        with target.open("xb") as stream:
            stream.write(raw)
    verify_files(destination / "plugin")
    print("已生成本机安装源。请核实版本与钩子，再按安装说明操作。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--approved")
    args = parser.parse_args()
    try:
        prepare(args.destination, args.approved)
    except (OSError, ValueError, KeyError, TypeError, IndexError, RuntimeError) as error:
        raise SystemExit(str(error)) from None
