"""`browser.*`：平台内置的浏览器工具。

移植自 [octop-browser](https://github.com/TencentCloud/octop-browser) 1.0.1（MIT），
宿主接线是自写的：上游只提供 CDP 与动作集，profile / 生命周期 / 产物归我们。

## P0 只有只读三件套

`browser.navigate` / `browser.dom_tree` / `browser.screenshot`。交互类
（click / type / fill / press / select / scroll / hover）在 P1 才开，因为它们是
写操作，要挂审批链；`eval_js` 不在 P0 里——它等于给模型一个能读 cookie 的
任意 JS 执行入口。

## 治理姿态

- **默认不注册**：`BROWSER_ENABLED=true` 才注册（同 git 工具的门控）；
- **不进 `DEFAULT_ALLOWED_TOOLS`**：没有策略规则命中时按 deny-by-default 被拒；
- **不开目录隔离 Agent**：它们会被 `PolicyEngine.directory_guard_enabled` 那条拦下，
  这是有意的——浏览器不是文件系统通道，接进去要单独论证；
- **profile 由宿主派生**：工具 schema 里没有 `profile` 参数，模型给不了。

## 截图 = 产物

上游的 `screenshot` 返回的是**文件路径**，而 `collect_workspace_images` 只从登记过的
`ToolArtifact` 里取图片。所以截图必须写进存储后端并登记，否则模型拿到的只是个
它读不到的路径，视觉回灌与产物中心都不会有这张图。
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant
from app.models.entities import ToolDefinition
from app.services.artifacts.service import ArtifactStore, CollectedArtifact
from app.services.browser import sessions
from app.services.browser.profiles import (
    allowed_hosts,
    browser_enabled,
    profile_name,
)

logger = logging.getLogger(__name__)

BROWSER_NAVIGATE_TOOL = "browser.navigate"
BROWSER_DOM_TOOL = "browser.dom_tree"
BROWSER_SCREENSHOT_TOOL = "browser.screenshot"

BROWSER_TOOL_NAMES = (
    BROWSER_NAVIGATE_TOOL,
    BROWSER_DOM_TOOL,
    BROWSER_SCREENSHOT_TOOL,
)

# 上游 dom_tree 的四档；档位越高 token 越多（minimal ~50，full 1k~3k）。
DOM_LEVELS = ("minimal", "interactive", "full", "structured")

# 单次动作的超时：首屏导航要把 Chrome 拉起来，给得比普通内置工具宽。
TOOL_TIMEOUT_SECONDS = 120.0


@dataclass(frozen=True)
class BrowserTool:
    """一个浏览器工具的规格。"""

    name: str
    description: str
    schema: dict[str, Any]
    read_only: bool


BROWSER_TOOLS: tuple[BrowserTool, ...] = (
    BrowserTool(
        name=BROWSER_NAVIGATE_TOOL,
        description=(
            "在浏览器里打开一个网址（http/https）。同一个 Agent 复用同一份登录态，"
            "所以需要登录的站点只需登录一次。打开后先调 browser.dom_tree 看页面结构，"
            "不要凭猜测操作。"
        ),
        schema={
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "要打开的完整网址，必须以 http:// 或 https:// 开头。",
                }
            },
            "required": ["url"],
            "additionalProperties": False,
        },
        read_only=True,
    ),
    BrowserTool(
        name=BROWSER_DOM_TOOL,
        description=(
            "导出当前页面的多级 DOM，元素带稳定 ref。级次越高信息越全、token 越多："
            "minimal 只看标题与网址，interactive（默认）给可点击/可输入元素，"
            "full 给整页正文，structured 给 JSON。"
        ),
        schema={
            "type": "object",
            "properties": {
                "level": {
                    "type": "string",
                    "enum": list(DOM_LEVELS),
                    "description": "DOM 详细程度，默认 interactive。",
                }
            },
            "additionalProperties": False,
        },
        read_only=True,
    ),
    BrowserTool(
        name=BROWSER_SCREENSHOT_TOOL,
        description=(
            "截取当前页面，图片会作为产物保存（可在产物中心查看，并回灌给视觉模型）。"
            "页面长、只需要局部时优先用 dom_tree，别反复截图。"
        ),
        schema={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        read_only=True,
    ),
)

_TOOL_BY_NAME = {tool.name: tool for tool in BROWSER_TOOLS}


# ---------------------------------------------------------------------------
# 注册
# ---------------------------------------------------------------------------


def ensure_browser_tools(db: Session) -> list[str]:
    """把 `browser.*` 注册到**当前租户**的工具表，返回新建的工具名。

    只在 `BROWSER_ENABLED=true` 且 `octop-browser` 已安装时注册；默认**停用**姿态
    由策略层保证（注册 != 可用）：没有 allow 规则，模型照样调不到。
    """
    if not browser_enabled():
        return []
    try:
        import octop_browser  # noqa: F401, PLC0415
    except ImportError:
        logger.warning("BROWSER_ENABLED=true 但 octop-browser 未安装，已跳过浏览器工具注册")
        return []

    created: list[str] = []
    for tool in BROWSER_TOOLS:
        existing = db.scalar(select(ToolDefinition).where(ToolDefinition.name == tool.name))
        if existing is not None:
            continue
        try:
            with db.begin_nested():
                db.add(
                    ToolDefinition(
                        name=tool.name,
                        description=tool.description,
                        input_schema=tool.schema,
                        execution_type="builtin",
                        enabled=True,
                        read_only=tool.read_only,
                        timeout_seconds=TOOL_TIMEOUT_SECONDS,
                    )
                )
                created.append(tool.name)
        except IntegrityError:
            # 并发下另一个请求已经建好了
            logger.debug("browser tool already registered by another request")
    return created


# ---------------------------------------------------------------------------
# 执行
# ---------------------------------------------------------------------------


async def run_browser_tool(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    artifact_store: ArtifactStore | None = None,
    invocation_id: str | None = None,
    run_id: str | None = None,
    agent_id: str | None = None,
) -> dict[str, Any]:
    """执行一个浏览器工具。返回给模型的结果结构与执行器产物保持一致。"""
    tool = _TOOL_BY_NAME.get(tool_name)
    if tool is None:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            f"工具 {tool_name} 没有浏览器实现",
            status_code=500,
        )
    _require_dependency()
    # 执行期再查一次开关：注册过的工具行可能还在库里，光靠「播种时没注册」
    # 挡不住已经注册过的那一批——关掉开关必须**立即**停用，而不是等重启。
    if not browser_enabled():
        raise AppError(
            ErrorCode.POLICY_DENIED,
            "浏览器工具未启用（BROWSER_ENABLED=false）",
            status_code=403,
        )

    profile = profile_name(tenant_id=current_tenant(), agent_id=agent_id)

    if tool_name == BROWSER_NAVIGATE_TOOL:
        url = _checked_url(arguments)
        session = await sessions.get_session(profile)
        result = await session.navigate(url)
    elif tool_name == BROWSER_DOM_TOOL:
        level = _checked_level(arguments)
        session = await sessions.get_session(profile)
        result = await session.dom_tree(level=level)
    else:
        session = await sessions.get_session(profile)
        result = await session.screenshot()

    payload = _payload(result)
    if tool_name == BROWSER_SCREENSHOT_TOOL and payload["success"]:
        payload["artifacts"] = await _persist_screenshot(
            result,
            artifact_store=artifact_store,
            invocation_id=invocation_id,
            run_id=run_id,
        )
    return payload


def _require_dependency() -> None:
    try:
        import octop_browser  # noqa: F401, PLC0415
    except ImportError as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "octop-browser 未安装，浏览器工具不可用",
            status_code=503,
        ) from exc


def _checked_url(arguments: dict[str, Any]) -> str:
    """只放行 http/https，并在配了白名单时按主机名过滤。

    注意：这是**主机名**级别的检查，不做 DNS 解析后的 IP 校验。一个解析到
    `127.0.0.1` 的公网域名仍能穿过这里——真正的出口管控要靠在 Chrome 前面挂代理。
    """
    url = str(arguments.get("url") or "").strip()
    if not url:
        raise AppError(ErrorCode.VALIDATION_ERROR, "url 不能为空", status_code=422)
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"}:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "只允许 http/https 网址",
            status_code=422,
            details={"scheme": parts.scheme},
        )
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise AppError(ErrorCode.VALIDATION_ERROR, "网址缺少主机名", status_code=422)
    hosts = allowed_hosts()
    if hosts and not _host_allowed(host, hosts):
        raise AppError(
            ErrorCode.POLICY_DENIED,
            f"目标主机不在浏览器白名单内：{host}",
            status_code=403,
            details={"host": host},
        )
    return url


def _host_allowed(host: str, hosts: tuple[str, ...]) -> bool:
    return any(host == entry or host.endswith("." + entry) for entry in hosts)


def _checked_level(arguments: dict[str, Any]) -> str:
    level = str(arguments.get("level") or "interactive").strip().lower()
    if level not in DOM_LEVELS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"level 只能是 {'/'.join(DOM_LEVELS)}",
            status_code=422,
            details={"level": level},
        )
    return level


def _payload(result: Any) -> dict[str, Any]:
    """把上游 `ToolResult` 拍平成可 JSON 化的字典。"""
    content = getattr(result, "content", None)
    if isinstance(content, Path):
        content = str(content)
    metrics = getattr(result, "metrics", None)
    return {
        "success": bool(getattr(result, "success", False)),
        "content": content,
        "error": getattr(result, "error", None),
        "metadata": getattr(result, "metadata", None),
        "metrics": metrics.model_dump() if hasattr(metrics, "model_dump") else metrics,
    }


async def _persist_screenshot(
    result: Any,
    *,
    artifact_store: ArtifactStore | None,
    invocation_id: str | None,
    run_id: str | None,
) -> list[dict[str, Any]]:
    """把上游落盘的 PNG 收进产物存储，返回给模型看的清单。

    没有运行上下文（手工调用、测试）时只回路径，不登记——登记需要
    invocation / run，凭空造一个会让产物挂在不存在的关系上。
    """
    raw = getattr(result, "content", None)
    if not isinstance(raw, str) or not raw:
        return []
    source = Path(raw)
    if not source.is_file():
        logger.warning("浏览器截图文件不存在", extra={"fields": {"path": str(source)}})
        return []

    entry: dict[str, Any] = {
        "path": source.name,
        "size": source.stat().st_size,
        "artifact_id": None,
    }
    if artifact_store is None or not invocation_id or not run_id:
        return [entry]

    data = source.read_bytes()
    item = CollectedArtifact(
        relative_path=f"screenshots/{source.name}",
        source=source,
        size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )
    try:
        rows = artifact_store.persist(
            invocation_id=invocation_id,
            run_id=run_id,
            tool_name=BROWSER_SCREENSHOT_TOOL,
            artifacts=[item],
        )
    except OSError as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "截图已生成，但产物写入失败",
            status_code=500,
        ) from exc

    persisted = [{"path": row.path, "size": row.size_bytes, "artifact_id": row.id} for row in rows]
    if persisted:
        # 字节已经进存储后端，临时 PNG 不必留着（profile 目录只该有登录态）。
        try:
            source.unlink(missing_ok=True)
        except OSError:
            logger.debug("清理临时截图失败", extra={"fields": {"path": str(source)}})
        return persisted
    return [entry]


__all__ = [
    "BROWSER_DOM_TOOL",
    "BROWSER_NAVIGATE_TOOL",
    "BROWSER_SCREENSHOT_TOOL",
    "BROWSER_TOOLS",
    "BROWSER_TOOL_NAMES",
    "DOM_LEVELS",
    "ensure_browser_tools",
    "run_browser_tool",
]
