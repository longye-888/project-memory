"""新项目在当前 Codex 配置中可用的正式引擎。"""

from dataclasses import asdict
import os
from pathlib import Path
import shlex
import tempfile

from bindings import _lease, gateway_id
from bundles import Blocked, Engine, encode, home, installed, plain, read, record, require, sha


# 按发布方推荐顺序匹配运行文件。安装包仍须单独核验。
RELEASES = {
    "1.12.5": "6f90cea5d2cc2f66c249afbe1f2ca1cbc3aac5fa1e6a194b44341cee4badba37",
    "1.12.4": "524e092663947b50ef9f6dd2e1e795f925c15f59fe5baa5de82e9d6234595bda",
    "1.12.3": "6b4499ac82f88dff47f04938db556f8b4a8b36e1afb1d79165e56bca2077b935",
    "1.12.2": "92592157f31b179a68e01c5e880979861999340c95fbc1645780e39bf589d510",
}


def release(version: str) -> Engine:
    require(version in RELEASES, "不在正式版清单中，不能推荐给新项目")
    engine = installed(version)
    require(engine.digest == RELEASES[version], "正式版运行文件摘要不符，请核对安装来源")
    engine.verify()
    return engine


def preference() -> Engine | None:
    path = home() / "recommended.json"
    return Engine.parse(record(read(path, 1024))) if os.path.lexists(path) else None


def recommended() -> Engine:
    chosen = preference()
    if chosen:
        require(release(chosen.version) == chosen, "指定的推荐版已变化，请管理员复核")
        return chosen
    for version in RELEASES:
        if os.path.lexists(home() / "versions" / version):
            return release(version)
    raise Blocked("未找到已核验的本机正式版，请管理员先导入正式包")


def recommend(version: str | None, approval: str | None) -> dict:
    """管理员可覆盖新项目的默认值。已有选择不随之变化。"""
    if not version:
        require(approval is None, "变更推荐时请指定正式版")
        return {"recommended": recommended().version}
    engine = release(version)
    path = home() / "recommended.json"
    old = preference()
    token = sha(encode(["recommend", str(home()), asdict(old) if old else None, asdict(engine)]))[:32]
    if approval is None:
        return {"recommended": version, "plan": token}
    require(approval == token, "推荐计划已变化，请重新预览")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(encode(asdict(engine)))
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            with _lease(path.with_suffix(".lock"), switching=True):
                require(preference() == old and release(version) == engine, "推荐计划已失效")
                os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    return {"recommended": version, "applied": True}


def setup(base: Path) -> dict:
    """仅登记首次启用说明，不替换已有技能或启动钩子。"""
    gateway_id()
    engine = recommended()
    name = "project-memory-init"
    target = home().parent / "skills" / name
    command = (base / "pm.py").as_posix()
    require(command.isprintable() and chr(96) not in command, "请用普通安装路径登记初始化技能")
    quoted = "'" + command.replace("'", "''") + "'" if os.name == "nt" else shlex.quote(command)
    template = read(base / name / "SKILL.md").decode()
    contents = template.replace("{{PM_PATH}}", quoted).encode()
    target.parent.mkdir(exist_ok=True)
    plain(target.parent, directory=True)
    if os.path.lexists(target):
        plain(target, directory=True)
        require(read(target / "SKILL.md") == contents and len(list(target.iterdir())) == 1,
                "已有同名技能且内容不同，请管理员核对，未覆盖")
    else:
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            folder = Path(tmp) / name
            folder.mkdir()
            (folder / "SKILL.md").write_bytes(contents)
            folder.rename(target)
    return {"skill": str(target / "SKILL.md"), "recommended": engine.version}
