"""按需检查当前 Codex CLI 是否发现技能、启用钩子并确认信任。"""

import argparse
import json
import os
import re
import sys
from pathlib import Path
from queue import Empty, Queue
import shutil
import subprocess
from threading import Thread
from time import monotonic

import host
from workspace import INDEX, LEGACY, STATE, digest, existing


PLUGIN = "project-memory@project-memory-local"


SOURCE = Path(__file__).resolve().parents[3]


def build_id(base: Path) -> str:
    """只比对插件文件，不读取工作区或执行待比对副本。"""
    base = base.absolute()
    files = [".codex-plugin/plugin.json", "hooks/hooks.json", "hooks/start.py", "skills/project-memory/SKILL.md"]
    scripts = base / "skills/project-memory/scripts"
    if base.resolve() != base or scripts.resolve() != scripts or not scripts.is_dir():
        raise ValueError("插件目录无效")
    for item in scripts.glob("*.py"):
        if len(files) >= 64 or not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*\.py", item.name):
            raise ValueError("脚本清单异常")
        files.append(item.relative_to(base).as_posix())
    if "skills/project-memory/scripts/handoff.py" not in files:
        raise ValueError("缺少交接脚本")
    parts = []
    version = ""
    for name in sorted(files):
        path = base / name
        if path.resolve() != path or not path.is_file() or path.stat().st_size > 512 * 1024:
            raise ValueError("插件组件异常")
        with path.open("rb") as stream:
            raw = stream.read(512 * 1024 + 1)
        if len(raw) > 512 * 1024:
            raise ValueError("插件组件超出限制")
        if name == ".codex-plugin/plugin.json":
            manifest = json.loads(raw)
            version = manifest["version"]
            if manifest["name"] != "project-memory" or not re.fullmatch(r"\d+\.\d+\.\d+[\w.-]{0,40}", version):
                raise ValueError("插件清单异常")
        parts.append((name, digest(raw.replace(b"\r\n", b"\n"))))
    return f"{version} · {len(parts)} 个文件 · SHA-256 {digest(parts)}"


def report_build(label: str, path: Path) -> str:
    try:
        value = build_id(path)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError):
        print(label, "无法核实插件内容，请检查清单和插件目录。")
        return ""
    print(label, value)
    return value


def inspect_host(cwd: Path) -> tuple[list, list]:
    """只查询当前 CLI 的技能和钩子，不打开对话。"""
    cli = shutil.which("codex")
    if not cli or Path(cli).resolve().is_relative_to(cwd):
        raise ValueError("找不到工作区外的 Codex CLI")
    messages = Queue(maxsize=64)
    proc = subprocess.Popen([cli, "app-server", "--listen", "stdio://"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf8")

    reader, writer = proc.stdout, proc.stdin
    if reader is None or writer is None:
        proc.kill()
        proc.wait()
        raise ValueError("无法连接 CLI 清单服务")

    def collect():
        try:
            for line in reader:
                msg = json.loads(line)
                if isinstance(msg, dict) and "id" in msg:
                    messages.put(msg)
        except (ValueError, OSError):
            pass
        finally:
            messages.put(None)

    def request(method, params, number=None):
        msg = {"method": method, "params": params}
        if number is not None:
            msg["id"] = number
        writer.write(json.dumps(msg) + "\n")
        writer.flush()
        if number is None:
            return None
        while True:
            reply = messages.get(timeout=max(0.0, deadline - monotonic()))
            if reply is None or "error" in reply:
                raise ValueError("CLI 未返回可用的本机清单")
            if reply.get("id") == number and "result" in reply:
                return reply["result"]

    def items(name, number):
        result = request(name + "/list", {"cwds": [str(cwd)]}, number)
        if not isinstance(result, dict) or not isinstance(result.get("data"), list):
            raise ValueError("CLI 清单格式异常")
        rows = result["data"]
        if len(rows) != 1 or rows[0].get("errors"):
            raise ValueError("清单不完整")
        return [x for x in rows[0][name] if x.get("pluginId") == PLUGIN]

    deadline = monotonic() + 12
    try:
        Thread(target=collect, daemon=True).start()
        request("initialize", {"clientInfo": {"name": "project_memory", "version": "1"},
                               "capabilities": {"experimentalApi": True}}, 1)
        request("initialized", {})
        return items("skills", 2), items("hooks", 3)
    finally:
        try:
            writer.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def interpreter(command: str, cwd: Path) -> str:
    """只运行与诊断进程相同的解释器，不执行清单命令。"""
    match = re.match(r'^(?:"([^"]+)"|(\S+)) -I -B -X utf8 -c ', command)
    if not match:
        return "启动命令格式未知，未执行。请复核钩子来源"
    program = match[1] or match[2]
    if not Path(program).is_absolute() and program not in {"python", "python3"}:
        return "启动程序不明，未执行。请复核钩子来源"
    where = shutil.which(program)
    if not where:
        return "未找到。请用可运行的 Python 生成本机安装源"
    path = Path(where)
    if os.name == "nt" and any(x.lower() == "windowsapps" for x in path.parts):
        return "可能是 Windows 应用执行别名，未启动。请用真实 Python 路径生成本机安装源"
    if not path.is_absolute() or path.resolve().is_relative_to(cwd):
        return "路径位于工作目录内或不明确，未运行"
    try:
        if not path.samefile(sys.executable):
            return "与诊断脚本的解释器不同，未运行。请用目标解释器复核"
        probe = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c",
                                "import argparse,hashlib,json,pathlib,runpy,subprocess,sys;"
                                "print('.'.join(map(str,sys.version_info[:3])));"
                                "sys.exit(sys.version_info < (3,10))"],
                               capture_output=True, timeout=3, encoding="utf8")
        if not probe.returncode and re.fullmatch(r"\d+\.\d+\.\d+", probe.stdout.strip()):
            return "本机隔离执行和标准库通过 " + probe.stdout.strip()
    except subprocess.TimeoutExpired:
        return "执行超时。请检查解释器路径"
    except OSError:
        return "未能启动。请检查解释器路径"
    return "需要 Python 3.10+ 及标准库"


def project(cwd: Path, probe: str | None) -> None:
    target = host.nearest(cwd)
    if target is None:
        print("当前目录不在 Git 工作树内。请打开仓库根目录或其子目录，不向下查找。")
        print("本地启动预演无项目提醒。")
        return
    print("当前目录", "仓库根目录" if target == cwd else "仓库内子目录")
    if existing(target / STATE):
        data = host.settings(target)
        if not data["enabled"]:
            print("项目已停用。无启动提醒，未试读。")
            return
        print("项目已启用。授权文档目录数", len(data["docs"]))
    elif existing(target / LEGACY) or existing(target / INDEX):
        print("检测到索引。交接功能尚未启用。")
    else:
        print("项目未启用。首次使用先做只读评估，等待负责人确认。")
    print("本地启动预演", "可生成提醒" if host.hint(cwd) else "无提醒")
    if probe is not None:
        if probe and not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", probe):
            raise ValueError("无效工作线")
        script = Path(__file__).with_name("handoff.py")
        args = ["resume", *([probe] if probe else []), "--evidence"]
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(script), *args],
                                cwd=target, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=18)
        if result.returncode:
            print("本次试读未能直接恢复。用 status 选线，再查 resume 键 --evidence 及原件。")
        else:
            print("本次试读命中，交接引用匹配。仍须核实语义、时效和行动边界。")


def inventory(cwd: Path) -> None:
    skills, hooks = inspect_host(cwd)
    skill = any(s.get("enabled") for s in skills)
    print("当前 CLI 技能", "已启用" if skill else "未发现已启用的 Project Memory 技能")
    startup = [h for h in hooks if h.get("eventName") == "sessionStart" and h.get("enabled")]
    if not startup:
        print("SessionStart 未发现已启用的命令。检查插件版本与 Hooks 设置。")
    elif any(h.get("trustStatus") == "untrusted" for h in startup):
        print("SessionStart 已启用但未信任。请在 Hooks 检查命令后自行决定是否信任。")
    elif all(h.get("trustStatus") == "trusted" for h in startup):
        print("SessionStart 当前配置为已信任。仍需在目标项目新开会话验证实际调用。")
    else:
        print("SessionStart 已启用，信任状态待核实。")
    for entry in startup[:1]:
        src = Path(entry.get("sourcePath") or "")
        same = any(s.get("enabled") and Path(s.get("path") or "").resolve().parent.parent.parent
                   == src.resolve().parent.parent for s in skills)
        version = src.parent.parent.name
        if not re.fullmatch(r"\d+\.\d+\.\d+[\w.-]{0,40}", version):
            version = "版本未知"
        print("CLI 市场与清单版本", PLUGIN, version, "技能和钩子同源" if same else "来源待核对")
        installed = src.resolve().parent.parent
        if installed != SOURCE:
            print("诊断脚本来自另一份副本。本地预演仅代表诊断副本，请核对实际安装版本。")
            if same and src.is_absolute() and src.name == "hooks.json" and src.parent.name == "hooks":
                other = report_build("CLI 副本", installed)
                if other:
                    print("所列组件与诊断副本内容一致。" if other == build_id(SOURCE)
                          else "所列组件与诊断副本内容不同。同一编号不能证明功能一致。")
        print("启动解释器", interpreter(entry.get("command", ""), cwd))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe-resume", nargs="?", const="", help="只读试取交接，可指定工作线")
    parser.add_argument("--build", nargs="?", type=Path, const=SOURCE, metavar="PLUGIN",
                        help="只比对插件内容，默认查看本脚本所属副本，可指定含清单的插件目录")
    args = parser.parse_args()
    if args.build is not None:
        if args.probe_resume is not None:
            parser.error("--build 与 --probe-resume 请分开使用")
        if not report_build("插件内容", args.build):
            raise SystemExit(1)
        return
    report_build("诊断副本", SOURCE)
    cwd = Path.cwd()
    try:
        project(cwd, args.probe_resume)
    except (OSError, KeyError, ValueError, TypeError, subprocess.SubprocessError):
        print("目录或本地授权异常。检查启用、工作树身份和忽略规则，勿自动重建。")
    print("真实启动与注入未知。须在目标会话首轮核对宿主事件和提醒。")
    print("自主恢复未知。只有 status 或看到提醒不能证明已读取交接。")
    try:
        inventory(cwd)
    except (OSError, KeyError, ValueError, Empty, AttributeError, TypeError, subprocess.SubprocessError):
        raise SystemExit("当前 CLI 清单不可用。请在宿主中核对插件、Hooks 和信任状态。") from None


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, AttributeError, TypeError, ValueError, Empty, subprocess.SubprocessError):
        raise SystemExit("未能核实，请检查工作目录、配置和解释器。") from None
