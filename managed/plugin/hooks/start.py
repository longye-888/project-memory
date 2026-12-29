"""仅调度当前工作树已绑定的启动处理程序。"""
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/project-memory/scripts"))
    from bridge import Blocked, ERRORS, startup
    try:
        startup()
    except (Blocked, *ERRORS):
        pass
