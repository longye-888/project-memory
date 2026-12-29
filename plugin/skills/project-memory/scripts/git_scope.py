"""仅沿用宿主明确列出的当前工作树，不保留通配目录。"""

import os
from pathlib import Path
import re


def git_scope() -> list[str]:
    count = os.environ.get("GIT_CONFIG_COUNT", "")
    if os.name != "nt" or not re.fullmatch(r"[1-9][0-9]?", count):
        return []
    cwd = Path.cwd()
    root = next((p for p in (cwd, *cwd.parents) if os.path.lexists(p / ".git")), None)
    if root is None or root.resolve(strict=True) != root:
        return []
    for n in reversed(range(int(count))):
        if os.environ.get(f"GIT_CONFIG_KEY_{n}", "").lower() != "safe.directory":
            continue
        value = os.environ.get(f"GIT_CONFIG_VALUE_{n}")
        if not value:
            break
        if "*" not in value and Path(value) == root and root.samefile(value):
            return ["-c", "safe.directory=" + root.as_posix()]
    return []
