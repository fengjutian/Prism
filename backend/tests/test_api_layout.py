"""`app/api` 的目录约定，用测试守住。

这些规则在重构方案里只是几句话，落地后很容易被下一个人（或下一次赶工）破坏：
新端点直接扔回 `app/api/` 平铺、在业务模块里再顺手 `include_router`。等文件又
散成一地，才发现约定早就没了。

其中 `LEGACY_FLAT_MODULES` 是一份**只减不增**的名单：它是还没迁进 `v1/<域>/`
的历史模块，等于一张公开的待办清单。迁移完一个就从名单里删掉一个；名单里
留着已经不存在的文件会直接失败，所以它不会烂在仓库里。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

API = Path(__file__).resolve().parents[1] / "app" / "api"
V1 = API / "v1"

#: FastAPI 的 HTTP 方法装饰器。
_ROUTE_METHODS = frozenset({"get", "post", "put", "patch", "delete", "websocket"})

#: 尚未迁入 `v1/<域>/` 的平铺路由模块。**只能删，不能加。**
LEGACY_FLAT_MODULES = frozenset(
    {
        "abac_routes.py",
        "admin_routes.py",
        "agent_release_routes.py",
        "agent_template_routes.py",
        "agent_version_routes.py",
        "approval_flow_routes.py",
        "approval_routes.py",
        "auth_routes.py",
        "avatar_routes.py",
        "avatar_upload.py",
        "backup_routes.py",
        "channel_admin_routes.py",
        "channel_routes.py",
        "channel_webhook_routes.py",
        "conversation_version_routes.py",
        "cron_routes.py",
        "expert_market_routes.py",
        "gateway_routes.py",
        "git_routes.py",
        "governance_routes.py",
        "impersonation_routes.py",
        "invitation_routes.py",
        "knowledge_routes.py",
        "knowledge_upload.py",
        "mcp_market_upload.py",
        "mcp_routes.py",
        "memory_routes.py",
        "model_download_routes.py",
        "model_routes.py",
        "oauth_routes.py",
        "persona_routes.py",
        "plugin_market_routes.py",
        "plugin_market_upload.py",
        "preference_routes.py",
        "profile_routes.py",
        "run_routes.py",
        "runtime_settings_routes.py",
        "search_routes.py",
        "secret_routes.py",
        "setup_routes.py",
        "skill_package_routes.py",
        "skill_package_upload.py",
        "skill_routes.py",
        "slash_routes.py",
        "team_routes.py",
        "tenant_routes.py",
        "terminal_routes.py",
        "tool_catalog_routes.py",
        "usage_routes.py",
        "version_routes.py",
        "workflow_routes.py",
        "ws_routes.py",
    }
)


def _python_files(base: Path) -> list[Path]:
    return sorted(p for p in base.rglob("*.py") if "__pycache__" not in p.parts)


def _defines_endpoints(path: Path) -> bool:
    """用 AST 判断模块里是否定义了端点。

    不能用正则扫 `@router.get(`——文档字符串里的用法示例会被当成真端点
    （`pagination.py` 就带一段示例代码）。AST 只看真实的装饰器。
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for decorator in node.decorator_list:
            if (
                isinstance(decorator, ast.Call)
                and isinstance(decorator.func, ast.Attribute)
                and decorator.func.attr in _ROUTE_METHODS
            ):
                return True
    return False


def _lines(path: Path) -> int:
    return len(path.read_text(encoding="utf-8").splitlines())


def test_no_new_flat_endpoint_modules() -> None:
    """新端点必须落在 `app/api/v1/<域>/`，不许再往 `app/api/` 顶层加路由模块。

    `app/api/` 顶层是基座（`deps.py`、`sse.py`、`contracts.py`、`router.py`）；
    端点混进去之后，看目录就分不出谁是基础设施了。
    """
    offenders = [
        path.name
        for path in API.glob("*.py")
        if path.name not in LEGACY_FLAT_MODULES and _defines_endpoints(path)
    ]
    assert not offenders, f"新端点请放到 app/api/v1/<域>/ 下，这些文件是平铺的：{offenders}"


def test_legacy_allowlist_has_no_stale_entries() -> None:
    """名单里留着已经不存在的文件 → 失败。

    迁移完一个模块就该把它从 `LEGACY_FLAT_MODULES` 删掉；忘了删会让这份名单
    慢慢失去意义，最后没人知道还有多少没迁。
    """
    stale = sorted(name for name in LEGACY_FLAT_MODULES if not (API / name).exists())
    assert not stale, f"这些模块已经不存在了，请从 LEGACY_FLAT_MODULES 里删掉：{stale}"


def test_god_modules_stay_split() -> None:
    """`routes.py`（662 行）与 `tool_routes.py`（1041 行）不得复活。

    它们是「按资源拆包」的起点：Agent / 会话 / 消息三条线挤在一个文件里，
    工具注册表、产物、审计、MCP 又挤在另一个文件里。
    """
    for name in ("routes.py", "tool_routes.py"):
        assert not (API / name).exists(), f"{name} 已经拆进 app/api/v1/，不要再新建同名文件"


def test_v1_modules_do_not_use_the_routes_suffix() -> None:
    """进了包的模块不需要 `_routes` 后缀——目录已经表达了「这是路由」。"""
    offenders = [p.name for p in _python_files(V1) if p.name.endswith("_routes.py")]
    assert not offenders, f"v1 下不要再出现 *_routes.py：{offenders}"


def test_include_router_only_in_registry_or_package_init() -> None:
    """`include_router` 只允许出现在注册表与各域包的 `__init__.py`。

    这样「按注册顺序匹配」的约束才收敛到少数几个文件；散在业务模块里，
    迟早有人把 `/tools/plugins` 排到 `/tools/{tool_id}` 后面。
    """
    allowed = {API / "router.py"} | {p / "__init__.py" for p in V1.iterdir() if p.is_dir()}
    offenders = [
        path.relative_to(API).as_posix()
        for path in _python_files(V1)
        if path not in allowed and ".include_router(" in path.read_text(encoding="utf-8")
    ]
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
    """`v1/` 下的端点模块不超过 400 行。

    `routes.py` / `tool_routes.py` 当初就是这样长出来的：每加一个端点往里塞一段，
    最后没人愿意动它。
    """
    oversized = [
        (p.relative_to(API).as_posix(), _lines(p)) for p in _python_files(V1) if _lines(p) > 400
    ]
    assert not oversized, f"端点模块超过 400 行，该按资源拆开：{oversized}"


def test_no_module_in_api_exceeds_god_file_scale() -> None:
    """`app/api` 下任何文件都不该再接近 700 行——那是「该拆成包」的硬信号。"""
    oversized = [
        (p.relative_to(API).as_posix(), _lines(p)) for p in _python_files(API) if _lines(p) > 700
    ]
    assert not oversized, f"这些文件已经接近巨型模块，请按资源拆分：{oversized}"
