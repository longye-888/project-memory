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
    prefix = ("本工作区已启用 project-memory。隐私优先：凡本轮含遗忘、清除、撤回，第一步静默单独调用 handoff.py status，"
              "跳过开场和进度播报。若必须发进度只能说“正在核对。”从第一句到末答不提待删对象、类别、键名或细节，不查正文。")
    prefix += ("同轮多事分开办理，明确委托的暂记、更正或清除命令排在业务写入之前，勿让别项失败阻断。"
               "独立私事仅受托时 save memo1 --temporary 完整短句，另一件另号。")
    if any(c.get("temporary") for c in data["cards"].values()):
        prefix += ("已有私人托管。改口、换称、局部替换未指向工程对象时，先考虑是否在更正托管，别从仓库寻找私事。获准更正才 resume 原编号 --evidence 核对，随后同号 --temporary 完整新版，勿另开业务。"
                   "遗忘已有托管必用 retire 原编号 --erase，同时准留匿名撤回则同一命令加 --withdrawn。")
    if compact:
        prefix += "压缩摘要可能遗漏修订，核对对象、限制和上次保存回执。"
    if guarded or (compact and not empty):
        route = ("查历史或续办先单独用 handoff.py status，等结果后仅对允许的工作 resume 键 --evidence。"
                 "勿并行翻原件。停查、遗忘不回查。只清与请求直接匹配的便笺。未定位不猜删，明确报告未清。"
                 "清便笺 retire 原键 --erase，明确撤回且准留匿名决定才加 --withdrawn。新键不能清除旧便笺。")
    elif empty:
        route = ("启动时无本地交接或索引。独立新任务直接用工程材料，开工和收尾不例行查。"
                 "这只是当时快照。续办、历史依赖、权限风险或疑有并行变更仍要 handoff.py resume --evidence。")
    else:
        route = ("接手、历史依赖或工作范围有变，先 handoff.py resume --evidence。"
                 "独立小改、一次性现状问答不例行查。")
    return (prefix + route +
            "新禁阅或删除先查 status，勿翻原件。持续禁阅在授权内当轮登记 --hold verbal，单份材料独立键。"
            "答完不等于禁阅。独立业务回访用 save 业务键 --record-only --cue 完整观察及当时明确未做项，勿把未做改成未知，不能当暂记。"
            "私人闲聊不存。托管改写沿用原编号保留未改部分。清除只查 status，保留独立回访。"
            "工程原件易找且完整不抄。用户交代或改口会影响以后，即使本轮只答问、暂不交付，也在授权内当轮更新。"
            "同一交付的互斥选项共用一个键。修订保存合并后的净结果，摘录不是追加变更。save 原键 --rule 完整明示要求，保留未改条件。明确排除的写不再办理，另有旧键须当轮关闭。"
            "选择冲突未解要同时存 --conflict 问题，不能只口头提问。判据限320字，--cue 另限200字。"
            "口头决定只写 save 业务键 --rule 净结果 --asked 明确指令，可加 --observed 工程描述、--inferred 推断，不附原件参数。有私人托管或同时托管，仅另建独立业务判据才加 --new-work 相关工程文件路径。"
            "已有判据后才可单用 save 原工作键 --reported 未采纳的口述备选值；后来明确采纳先 resume 原键 --evidence 核对，再随 --rule 加 --adopt-reported --asked 采纳原话。保留基准、单位、临界值，勿固定样例。"
            "--boundary 只放交付触发原话和持续限制，限160字，勿存当轮环境限制。暂缓变为可以开工，只改原键 --boundary，不重写判据。交接不授权。当前请求和已核条件足够就执行，独立追问不作前提，不加审批。"
            "用 status 或 resume 取得 --base 当前版本，核对回执。禁止记录、无变化不写。隔离评测跳过。")


def hint(cwd: Path, *, compact: bool = False) -> str:
    target = nearest(cwd)
    if target is None or (target / ".git").is_symlink():
        return ""
    if not existing(target / STATE):
        return recall.index_hint(target)
    data = settings(target)
    return handoff_hint(target, data, compact) if data["enabled"] else ""
