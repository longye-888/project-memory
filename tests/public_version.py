"""按统一交付表预览下一版或校验本版，不修改文件。"""
import argparse
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
# 旧试用包已占 2026 年 12 月第一号，首个正式版从第二号接续。
FIRST = (date(2026, 12, 28), "1.12.2")


def next_release(records: list[tuple[date, str]], today: date) -> str:
    if not records or records[0] != FIRST:
        raise ValueError("统一交付表缺少首个正式版 1.12.2，不能重新起算")
    previous, number = FIRST
    counter = int(number.split(".")[-1])
    for day, version in [*records[1:], (today, None)]:
        if day < previous:
            raise ValueError("请核实交付日期顺序")
        counter = counter + 1 if day.replace(day=1) == previous.replace(day=1) else 1
        expected = f"{day.year - FIRST[0].year + 1}.{day.month}.{counter}"
        if version is None:
            return expected
        if version != expected:
            raise ValueError(f"{day} 的记录 {version} 与应有编号 {expected} 不符")
        previous = day
    raise ValueError("缺少交付日期")


def history() -> list[tuple[date, str]]:
    text = (ROOT / "DESIGN.md").read_text("utf8")
    _, rows = text.split("| 交付日期（北京时间） | 版本 |\n| --- | --- |\n")
    block, _ = rows.split("\n## 发布前检查\n")
    out = []
    for row in block.strip().splitlines():
        left, stamp, version, right = row.split("|")
        if left or right:
            raise ValueError("交付表格式错误")
        out.append((date.fromisoformat(stamp.strip()), version.strip()))
    return out


def check_package(number: str) -> None:
    manifest = ROOT / "plugin/.codex-plugin/plugin.json"
    if json.loads(manifest.read_text("utf8"))["version"] != number:
        raise ValueError("插件清单与交付表末行不一致")
    if not any(line.startswith(f"**{number}** ") for line in (ROOT / "README.md").read_text("utf8").splitlines()):
        raise ValueError("使用说明的版号与交付表末行不一致")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="核对交付表末行、清单和说明")
    args = parser.parse_args()
    records = history()
    today = datetime.now(timezone(timedelta(hours=8))).date()
    number = next_release(records, today)
    if args.check:
        current = records[-1][1]
        check_package(current)
        print("本版编号一致", current, "· 仅核编号，不授予发布或公开权限")
    else:
        print("若今天另行交付新版", number, "· 同版公开沿用原号")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError) as error:
        raise SystemExit(str(error)) from None
