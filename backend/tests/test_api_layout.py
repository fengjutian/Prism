"""`app/api` 的目录约定，用测试守住。

这些规则在重构方案里只是几句话，落地后很容易被下一个人（或下一次赶工）破坏：
新端点直接扔回 `app/api/` 平铺、在业务模块里再抄一份 `APIRouter(prefix="/api/v1")`
顺手 `include_router`。等到文件又散成一地，才发现约定早就没了。

所以这里把约定写成断言。规则都是**结构性**的，不依赖具体端点数量，新增功能
不会让它们变红。
"""

from __future__ import annotations

import re
from pathlib import Path

API = Path(__file__).resolve().parents[1] / "app" / "api"
V1 = API / "v1"


def _python_files(base: Path) -> list[Path]:
    return sorted(p for p in base.rglob("*.py") if "__pycache__" not in p.parts)


def test_api_root_has_no_endpoints() -> None:
    """`app/api/` 顶层只放基座与注册表，端点一律在 `v1/` 下。

    平铺在顶层的 `*_routes.py` 是重构前的形态：业务路由和 `deps.py` / `sse.py`
    混在一起，看目录分不出谁是基础设施。
    """
    offenders = []
    for path in _python_files(API):
        if V1 in path.parents:
            continue
        text = path.read_text(encoding="utf-8")
        if re.search(r"^@\w+\.(?:get|post|put|patch|delete|websocket)\(", text, re.MULTILINE):
            offenders.append(path.relative_to(API).as_posix())
    assert not offenders, f"端点必须放在 app/api/v1/<域>/ 下，这些文件违反了约定：{offenders}"


def test_v1_modules_do_not_use_the_routes_suffix() -> None:
    """进了包的模块不再需要 `_routes` 后缀——目录已经表达了「这是路由」。"""
    offenders = [p.name for p in _python_files(V1) if p.name.endswith("_routes.py")]
    assert not offenders, f"v1 下不要再出现 *_routes.py：{offenders}"


def test_include_router_only_in_registry_or_package_init() -> None:
    """`include_router` 只允许出现在注册表与各域包的 `__init__.py`。

    这样「按注册顺序匹配」的约束才收敛到少数几个文件里；散在业务模块里
    迟早会有人把 `/tools/plugins` 排到 `/tools/{tool_id}` 后面。
    """
    allowed = {API / "router.py"} | {p / "__init__.py" for p in V1.iterdir() if p.is_dir()}
    offenders = []
    for path in _python_files(API):
        if path in allowed:
            continue
        if ".include_router(" in path.read_text(encoding="utf-8"):
            offenders.append(path.relative_to(API).as_posix())
    assert not offenders, f"include_router 只该出现在 api/router.py 或域包 __init__.py：{offenders}"


def test_every_v1_package_exposes_a_router() -> None:
    """每个域包都对外暴露 `router`，注册表只认这个名字。"""
    packages = [p for p in V1.iterdir() if p.is_dir() and (p / "__init__.py").is_file()]
    missing = [
        p.name
        for p in packages
        if not re.search(r"^router = APIRouter\(", (p / "__init__.py").read_text(encoding="utf-8"), re.MULTILINE)
    ]
    assert not missing, f"这些域包的 __init__.py 没有定义 router：{missing}"


def test_endpoint_modules_stay_small() -> None:
    """单文件超过 400 行就该拆。

    `routes.py`（662 行）与 `tool_routes.py`（1041 行）当初就是这样长出来的：
    每加一个端点往里塞一段，最后没人愿意动它。
    """
    oversized = [
        (p.relative_to(API).as_posix(), len(p.read_text(encoding="utf-8").splitlines()))
        for p in _python_files(V1)
        if len(p.read_text(encoding="utf-8").splitlines()) > 400
    ]
    assert not oversized, f"端点模块超过 400 行，该按资源拆开：{oversized}"
