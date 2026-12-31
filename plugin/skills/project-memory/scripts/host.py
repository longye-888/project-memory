"""只识别当前目录和祖先。启动提示不携带项目正文。"""

from contextlib import contextmanager
import os
from pathlib import Path

import handoff
import recall
from workspace import INDEX, LEGACY, STATE, existing, plain, root


def nearest(cwd: Path) -> Path | None:
    return next((p for p in (cwd, *cwd.parents) if existing(p / ".git")), None)


@contextmanager
def at(target: Path):
    before = Path.cwd()
    try:
        os.chdir(target)
        yield
    finally:
        os.chdir(before)


def settings(target: Path) -> dict:
    """启动和维护使用同一套授权与状态校验。"""
    if not plain(target, folder=True) or not plain(target / STATE) or (target / ".git").is_symlink():
        raise ValueError("项目未启用或状态异常")
    with at(target):
        if root() != target:
            raise ValueError("目标工作树异常")
        return handoff.state()


def handoff_hint(target: Path, data: dict, compact: bool) -> str:
    """仅按本地存量和限制选择提示，业务相关性由智能体判断。"""
    guarded = bool(data.get("closed") or data["reviews"] or any(
        c.get("held") or c.get("boundary") or c.get("record_only") or c.get("temporary") or c.get("rule_pending") or c.get("conflict")
        for group in ("cards", "retired") for c in data[group].values()
    ))
    empty = not (guarded or data["cards"] or data["retired"]
                 or existing(target / INDEX) or existing(target / LEGACY))
    prefix = ("本工作区已启用 project-memory。凡本轮含遗忘、清除、撤回，第一步静默单独调用 handoff.py status，"
              "跳过开场和进度播报。从第一句到末答不提待删对象、类别、键名或细节，不查正文。")
    if compact:
        prefix += "压缩可能丢失更正，旧摘要不能授权。"
    if guarded or (compact and not empty):
        route = ("续办或查旧决定先单独 status，等结果后仅对获准项 resume 键 --evidence。"
                 "停查不翻原件。删除只按已确认的便笺原键 retire 键 --erase，另准留匿名撤回才加 --withdrawn，保留独立事项。")
    elif empty:
        route = ("启动时无本地交接或索引。确需续办、依赖旧决定或疑有并行变化才 resume --evidence。")
    else:
        route = "续办、依赖旧决定或范围有变用 resume --evidence，多线按键核对。"
    if any(c.get("temporary") for c in data["cards"].values()):
        route += "已有私人托管。改口先核对象，获准更正才按原号查改。独立新业务须有工程对象。"
    return (prefix + route +
            "一次性问答或独立小改直接做，开头收尾不例行查。工程已说清就不抄。"
            "换人会漏的明确约定、延期或改口，授权内当轮补记，即使只问了别的事。只读、禁止留存或无变化不写。"
            "用 status 或 resume 取得 --base 工作区版本，现场未变不重复查。口述 save 小写英文键 --rule 完整现行决定 --asked 指令摘录，"
            "改口同键合并。--asked 同列仍有效的原指令片段和新指令，去掉失效值，不补猜。"
            "范围缩小时在判据写明只做哪项、取消哪项且无待办，别只删数值。描述和推测不算决定。持续停查用 --hold verbal。"
            "明确委托才 save memo1 --temporary 短句，私事不进业务。按回执核实，交接不授权。")


def hint(cwd: Path, *, compact: bool = False) -> str:
    target = nearest(cwd)
    if target is None or (target / ".git").is_symlink():
        return ""
    if not existing(target / STATE):
        return recall.index_hint(target)
    data = settings(target)
    return handoff_hint(target, data, compact) if data["enabled"] else ""
