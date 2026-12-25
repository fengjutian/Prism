"""`browser.*`：平台内置的浏览器工具。

移植自 [octop-browser](https://github.com/TencentCloud/octop-browser) 1.0.1（MIT），
宿主接线是自写的：上游只提供 CDP 与动作集，profile / 生命周期 / 产物归我们。

## 工具集

- **只读**：`navigate` / `dom_tree` / `screenshot` / `scroll` / `hover` / `wait`；
- **写操作**（`read_only=False`，在 Ask / Plan 模式下自动不可见）：
  `click` / `fill` / `type` / `press` / `select`。

`eval_js` 不在任何一期里——它等于给模型一个能读 cookie 的任意 JS 执行入口，
要开必须单独设计审批与范围。

## 治理姿态

- **默认不注册**：`BROWSER_ENABLED=true` 才注册（同 git 工具的门控），执行期还会再查一次；
- **不进 `DEFAULT_ALLOWED_TOOLS`**：没有策略规则命中时按 deny-by-default 被拒；
- **不逐次审批**：一次登录要十几次点击，逐次 HITL 等于不可用。放行边界是「哪些 Agent
  能调哪些 browser.*」（策略规则）；真需要人工确认的站点，把 `requires_approval` 或
  策略规则的 `approval_flow_id` 打开即可（工具行支持这两者，本模块不写死）；
- **目录隔离 Agent**：常规浏览器操作须显式授权，eval_js 仍受目录隔离拦截；
- **profile 由宿主派生**：工具 schema 里没有 `profile` 参数，模型给不了。

## 跳转守卫

`navigate` 的白名单检查发生在**打开之前**，但页面可能被 JS 或点击带到别处
（重定向、`target=_blank`、`location.href = ...`）。所以每次动作之后再查一遍
所有标签页的 URL：只要有一个落到白名单外，就**关掉整个会话**并报策略拒绝。
白名单为空时仍检查页面协议。

## 截图 = 产物

上游的 `screenshot` 返回的是**文件路径**，而 `collect_workspace_images` 只从登记过的
`ToolArtifact` 里取图片。所以截图必须写进存储后端并登记，否则模型拿到的只是个
它读不到的路径，视觉回灌与产物中心都不会有这张图。
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from functools import partial
from importlib import import_module
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant
from app.models.entities import ToolDefinition
from app.services.artifacts.service import ArtifactStore, CollectedArtifact
from app.services.browser import diagnostics, page_audit, sessions
from app.services.browser.layout import measure
from app.services.browser.observation import observe
from app.services.browser.profiles import (
    allowed_hosts,
    browser_enabled,
    profile_name,
)
from app.services.browser.stability import wait_for_stable

_load_octop_browser = partial(import_module, "octop_browser")

logger = logging.getLogger(__name__)

BROWSER_NAVIGATE_TOOL = "browser.navigate"
BROWSER_DOM_TOOL = "browser.dom_tree"
BROWSER_SCREENSHOT_TOOL = "browser.screenshot"
BROWSER_CLICK_TOOL = "browser.click"
BROWSER_FILL_TOOL = "browser.fill"
BROWSER_TYPE_TOOL = "browser.type"
BROWSER_PRESS_TOOL = "browser.press"
BROWSER_SELECT_TOOL = "browser.select"
BROWSER_SCROLL_TOOL = "browser.scroll"
BROWSER_HOVER_TOOL = "browser.hover"
BROWSER_WAIT_TOOL = "browser.wait"
BROWSER_BACK_TOOL = "browser.go_back"
BROWSER_FORWARD_TOOL = "browser.go_forward"
BROWSER_RELOAD_TOOL = "browser.reload"
BROWSER_EVAL_TOOL = "browser.eval_js"

# 会改动页面状态或提交数据的工具：read_only=False，Ask / Plan 模式自动不可见。
WRITE_TOOL_NAMES = (
    "browser.set_viewport",
    BROWSER_CLICK_TOOL,
    BROWSER_FILL_TOOL,
    BROWSER_TYPE_TOOL,
    BROWSER_PRESS_TOOL,
    BROWSER_SELECT_TOOL,
)

BROWSER_TOOL_NAMES = (
    *page_audit.BROWSER,
    *diagnostics.DESCRIPTIONS,
    "browser.wait_for_stable",
    "browser.capture_state",
    "browser.network_summary",
    "browser.capture_layout",
    "browser.explain_click",
    "browser.inspect_assets",
    "browser.set_viewport",
    BROWSER_NAVIGATE_TOOL,
    BROWSER_DOM_TOOL,
    BROWSER_SCREENSHOT_TOOL,
    BROWSER_CLICK_TOOL,
    BROWSER_FILL_TOOL,
    BROWSER_TYPE_TOOL,
    BROWSER_PRESS_TOOL,
    BROWSER_SELECT_TOOL,
    BROWSER_SCROLL_TOOL,
    BROWSER_HOVER_TOOL,
    BROWSER_WAIT_TOOL,
    BROWSER_BACK_TOOL,
    BROWSER_FORWARD_TOOL,
    BROWSER_RELOAD_TOOL,
)

# 默认不注册、要运维额外打开的工具。`eval_js` 能读 localStorage 与页面里的令牌，
# 所以它有两个开关（BROWSER_ENABLED + BROWSER_EVAL_JS_ENABLED），
# 而且注册时带 `requires_approval=True`——每次调用都要人批一次。
CONDITIONAL_TOOL_NAMES = (BROWSER_EVAL_TOOL,)

# 上游 dom_tree 的四档；档位越高 token 越多（minimal ~50，full 1k~3k）。
DOM_LEVELS = ("minimal", "interactive", "full", "structured")
SCROLL_DIRECTIONS = ("up", "down", "left", "right")

# 单次动作的超时：首屏导航要把 Chrome 拉起来，给得比普通内置工具宽。
TOOL_TIMEOUT_SECONDS = 120.0

_REF_DESCRIPTION = (
    "元素 ref，来自最近一次 browser.dom_tree 的输出（形如 btn_1 / inp_2）。**不要**自己编 ref，也不要凭坐标点击。"
)


@dataclass(frozen=True)
class BrowserTool:
    """一个浏览器工具的规格。"""

    name: str
    description: str
    schema: dict[str, Any]
    read_only: bool


BROWSER_TOOLS: tuple[BrowserTool, ...] = (
    *(
        BrowserTool(name, desc, {"type": "object", "properties": {}, "additionalProperties": False}, True)
        for name, (desc, _, _) in page_audit.BROWSER.items()
    ),
    *(
        BrowserTool(name, description, diagnostics.SCHEMA, True)
        for name, description in diagnostics.DESCRIPTIONS.items()
    ),
    BrowserTool(
        "browser.wait_for_stable",
        "等待目标可见、字体和可见图片加载完成，采样布局连续稳定至少 300 毫秒。",
        {
            "type": "object",
            "properties": {
                "selector": {"type": "string", "minLength": 1, "maxLength": 512},
                "timeout_ms": {"type": "integer", "minimum": 500, "maximum": 15000},
            },
            "additionalProperties": False,
        },
        True,
    ),
    BrowserTool(
        "browser.capture_state",
        "同一次操作记录当前页面 URL、视口、DOM 树和截图产物。",
        {"type": "object", "properties": {}, "additionalProperties": False},
        True,
    ),
    BrowserTool(
        "browser.network_summary",
        "汇总当前文档的资源类型、状态及加载耗时。",
        {"type": "object", "properties": {}, "additionalProperties": False},
        True,
    ),
    BrowserTool(
        "browser.inspect_assets",
        "检查指定元素实际选中的图片、固有及显示尺寸，以及 Chromium 实际用于渲染文字的字体。",
        {
            "type": "object",
            "properties": {"ref": {"type": "string", "minLength": 1}},
            "required": ["ref"],
            "additionalProperties": False,
        },
        True,
    ),
    BrowserTool(
        "browser.explain_click",
        "检查 DOM ref 在当前文档可见区域中心的点击命中、遮挡和禁用状态。只诊断，不触发点击。",
        {
            "type": "object",
            "properties": {"ref": {"type": "string", "minLength": 1}},
            "required": ["ref"],
            "additionalProperties": False,
        },
        True,
    ),
    BrowserTool(
        "browser.capture_layout",
        "读取最近一次 DOM 树中元素 ref 的位置、尺寸和计算样式。",
        {
            "type": "object",
            "properties": {"ref": {"type": "string", "minLength": 1}},
            "required": ["ref"],
            "additionalProperties": False,
        },
        True,
    ),
    BrowserTool(
        "browser.set_viewport",
        "按 CSS 像素设置当前标签页视口并返回实际尺寸。",
        {
            "type": "object",
            "properties": {
                key: {"type": "integer", "minimum": 240, "maximum": 3840} for key in ("width", "height")
            },
            "required": ["width", "height"],
            "additionalProperties": False,
        },
        False,
    ),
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
    BrowserTool(
        name=BROWSER_CLICK_TOOL,
        description=(
            "点击一个元素（按 dom_tree 给出的 ref）。会改变页面状态；点击链接会跳转。"
            "点完如果页面变了，重新 dom_tree 再继续。"
        ),
        schema={
            "type": "object",
            "properties": {"ref": {"type": "string", "description": _REF_DESCRIPTION}},
            "required": ["ref"],
            "additionalProperties": False,
        },
        read_only=False,
    ),
    BrowserTool(
        name=BROWSER_FILL_TOOL,
        description=(
            "把输入框的值**整体替换**成给定文本（比 type 快，适合填表）。"
            "不触发逐字符输入，需要模拟真实打字时才用 browser.type。"
        ),
        schema={
            "type": "object",
            "properties": {
                "ref": {"type": "string", "description": _REF_DESCRIPTION},
                "text": {"type": "string", "description": "要填入的文本。"},
            },
            "required": ["ref", "text"],
            "additionalProperties": False,
        },
        read_only=False,
    ),
    BrowserTool(
        name=BROWSER_TYPE_TOOL,
        description="像人一样逐字符输入（追加到当前光标位置），适合需要触发输入事件的场景。",
        schema={
            "type": "object",
            "properties": {
                "ref": {"type": "string", "description": _REF_DESCRIPTION},
                "text": {"type": "string", "description": "要输入的文本。"},
            },
            "required": ["ref", "text"],
            "additionalProperties": False,
        },
        read_only=False,
    ),
    BrowserTool(
        name=BROWSER_PRESS_TOOL,
        description=(
            "按一个键（Enter / Tab / Escape / ArrowDown 等）。"
            "注意 Enter 可能在表单里提交——提交前先确认填的是对的。"
        ),
        schema={
            "type": "object",
            "properties": {
                "key": {
                    "type": "string",
                    "description": "键名，例如 Enter、Tab、Escape、Backspace、ArrowDown。",
                }
            },
            "required": ["key"],
            "additionalProperties": False,
        },
        read_only=False,
    ),
    BrowserTool(
        name=BROWSER_SELECT_TOOL,
        description="在 <select> 下拉框里选中一个选项（按选项 value）。",
        schema={
            "type": "object",
            "properties": {
                "ref": {"type": "string", "description": _REF_DESCRIPTION},
                "value": {"type": "string", "description": "选项的 value 属性。"},
            },
            "required": ["ref", "value"],
            "additionalProperties": False,
        },
        read_only=False,
    ),
    BrowserTool(
        name=BROWSER_SCROLL_TOOL,
        description=(
            "滚动页面（或某个容器）。页面很长、目标元素在可视区外时，先滚一段再 dom_tree，比整页 full 更省 token。"
        ),
        schema={
            "type": "object",
            "properties": {
                "direction": {
                    "type": "string",
                    "enum": list(SCROLL_DIRECTIONS),
                    "description": "方向，默认 down。",
                },
                "amount": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 5000,
                    "description": "滚动像素，默认 300。",
                },
                "ref": {
                    "type": "string",
                    "description": "可选：只滚动这个元素所在的容器。",
                },
            },
            "additionalProperties": False,
        },
        read_only=True,
    ),
    BrowserTool(
        name=BROWSER_HOVER_TOOL,
        description="把鼠标移到某个元素上（触发 hover 才出现的菜单/提示）。",
        schema={
            "type": "object",
            "properties": {"ref": {"type": "string", "description": _REF_DESCRIPTION}},
            "required": ["ref"],
            "additionalProperties": False,
        },
        read_only=True,
    ),
    BrowserTool(
        name=BROWSER_WAIT_TOOL,
        description=(
            "等到页面满足某个条件：URL 含某段、出现某段文本、或某个选择器出现。"
            "三个条件至少给一个；等待超时返回 success=false，不要死循环重试。"
        ),
        schema={
            "type": "object",
            "properties": {
                "url_contains": {
                    "type": "string",
                    "description": "URL 里应包含的子串。",
                },
                "text": {"type": "string", "description": "页面里应出现的文本。"},
                "selector": {
                    "type": "string",
                    "description": "应出现的 CSS 选择器。",
                },
                "timeout_ms": {
                    "type": "integer",
                    "minimum": 100,
                    "maximum": 60000,
                    "description": "最长等待毫秒数，默认 10000。",
                },
            },
            "anyOf": [
                {"required": ["url_contains"]},
                {"required": ["text"]},
                {"required": ["selector"]},
            ],
            "additionalProperties": False,
        },
        read_only=True,
    ),
    BrowserTool(
        name=BROWSER_BACK_TOOL,
        description="后退一页（等价于浏览器后退键）。返回后页面变了，重新 dom_tree。",
        schema={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        read_only=True,
    ),
    BrowserTool(
        name=BROWSER_FORWARD_TOOL,
        description="前进一页。",
        schema={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        read_only=True,
    ),
    BrowserTool(
        name=BROWSER_RELOAD_TOOL,
        description="重新加载当前页面。页面卡在旧状态、或等不到目标元素时用。",
        schema={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        read_only=True,
    ),
    BrowserTool(
        name=BROWSER_EVAL_TOOL,
        description=(
            "在当前页面执行一段 JavaScript 并返回结果（需要运维打开 BROWSER_EVAL_JS_ENABLED，"
            "且每次调用都要人工审批）。只做 dom_tree 表达不了的事；能用 dom_tree 看到的就不要用它。"
        ),
        schema={
            "type": "object",
            "properties": {
                "expression": {
                    "type": "string",
                    "maxLength": 4000,
                    "description": "要执行的 JS 表达式，返回值必须可序列化（例如 document.title）。",
                }
            },
            "required": ["expression"],
            "additionalProperties": False,
        },
        read_only=False,
    ),
)

# 默认全开的那批（`eval_js` 单独按开关加）
BROWSER_TOOLS_DEFAULT: tuple[BrowserTool, ...] = tuple(
    tool for tool in BROWSER_TOOLS if tool.name not in CONDITIONAL_TOOL_NAMES
)

_TOOL_BY_NAME = {tool.name: tool for tool in BROWSER_TOOLS}


def browser_eval_js_enabled() -> bool:
    """`eval_js` 的第二个开关：`BROWSER_EVAL_JS_ENABLED`，默认关。"""
    return bool(settings.browser_eval_js_enabled)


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
        _load_octop_browser()
    except ImportError:
        logger.warning("BROWSER_ENABLED=true 但 octop-browser 未安装，已跳过浏览器工具注册")
        return []

    created: list[str] = []
    candidates = list(BROWSER_TOOLS_DEFAULT)
    if browser_eval_js_enabled():
        candidates.extend(tool for tool in BROWSER_TOOLS if tool.name in CONDITIONAL_TOOL_NAMES)
    for tool in candidates:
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
                        # eval_js 每次调用都要人批：它是唯一能读到页面内令牌的工具。
                        requires_approval=tool.name in CONDITIONAL_TOOL_NAMES,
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
    # eval_js 还有第二道开关：工具行可能在上次打开时留在库里，这里必须再查一次。
    if tool_name in CONDITIONAL_TOOL_NAMES and not browser_eval_js_enabled():
        raise AppError(
            ErrorCode.POLICY_DENIED,
            "browser.eval_js 未启用（BROWSER_EVAL_JS_ENABLED=false）",
            status_code=403,
        )

    tenant = current_tenant()
    profile = profile_name(tenant_id=tenant, agent_id=agent_id)
    # 参数校验必须在拉起 Chrome **之前**：一个错参数不该让服务端白开一个浏览器。
    kwargs = _action_kwargs(tool_name, arguments)
    method = _METHOD_NAME.get(tool_name, tool_name.removeprefix("browser."))

    # 同一个 profile 上的动作串行执行：同一个 Agent 的 chat 与 cron、或者一轮里的
    # 并发工具调用都会落到同一个 Chrome，不串行就会互相把页面切走。
    async with sessions.action_guard(profile):
        session = await sessions.get_session(profile, tenant_id=tenant, agent_id=agent_id)
        if tool_name in page_audit.BROWSER:
            await _after_action(session, profile, tool_name)
            data = await page_audit.report(session, tool_name)
            await _after_action(session, profile, tool_name)
            return {"success": True, "content": data}
        if tool_name in diagnostics.DESCRIPTIONS:
            await _after_action(session, profile, tool_name)
            hosts = allowed_hosts()
            data = diagnostics.report(session, tool_name, lambda url: _tab_url_allowed(url, hosts), **kwargs)
            return {"success": True, "content": data}
        if tool_name == "browser.wait_for_stable":
            await _after_action(session, profile, tool_name)
            data = await wait_for_stable(session._internal.client, **kwargs)
            await _after_action(session, profile, tool_name)
            return {"success": True, "content": data}
        if tool_name in {"browser.capture_state", "browser.network_summary"}:
            return await observe(session, profile, tool_name, artifact_store, invocation_id, run_id)
        if tool_name in {
            "browser.capture_layout",
            "browser.set_viewport",
            "browser.explain_click",
            "browser.inspect_assets",
        }:
            data = await measure(session, tool_name, kwargs)
            await _after_action(session, profile, tool_name)
            return {"success": True, "content": data}
        result = await getattr(session, method)(**kwargs)
        payload = _payload(result)
        if payload["success"]:
            # 动作之后：记会话状态（面板要看）+ 跳转守卫
            # （JS 跳转 / target=_blank / 重定向都逃不过这一关）。
            await _after_action(session, profile, tool_name)

    if tool_name == BROWSER_SCREENSHOT_TOOL and payload["success"]:
        payload["artifacts"] = await _persist_screenshot(
            result,
            artifact_store=artifact_store,
            invocation_id=invocation_id,
            run_id=run_id,
        )
        if payload["artifacts"] and payload["artifacts"][0].get("artifact_id"):
            await sessions.record_action(profile, action=tool_name, screenshot=payload["artifacts"][0])
    return payload


def _require_dependency() -> None:
    try:
        _load_octop_browser()
    except ImportError as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "octop-browser 未安装，浏览器工具不可用",
            status_code=503,
        ) from exc


# 工具名 → 上游 Session 方法名（只有 dom_tree 与工具名不同）。
_METHOD_NAME = {BROWSER_DOM_TOOL: "dom_tree"}


def _action_kwargs(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """校验模型给的参数，并翻译成上游 Session 方法的关键字参数。"""
    if tool_name in page_audit.BROWSER:
        return {}
    if tool_name in diagnostics.DESCRIPTIONS:
        return diagnostics.options(arguments)
    if tool_name == "browser.wait_for_stable":
        timeout = arguments.get("timeout_ms", 5000)
        if type(timeout) is not int or not 500 <= timeout <= 15000:
            raise AppError(ErrorCode.VALIDATION_ERROR, "等待时间须为 500 至 15000 毫秒", status_code=422)
        return {"selector": arguments.get("selector"), "timeout_ms": timeout}
    if tool_name in {"browser.capture_state", "browser.network_summary"}:
        return {}
    if tool_name in {"browser.capture_layout", "browser.explain_click", "browser.inspect_assets"}:
        return {"ref": _required_str(arguments, "ref")}
    if tool_name == "browser.set_viewport":
        if any(type(arguments.get(k)) is not int or not 240 <= arguments[k] <= 3840 for k in ("width", "height")):
            raise AppError(ErrorCode.VALIDATION_ERROR, "视口宽高必须为 240 至 3840 的整数", status_code=422)
        return {k: arguments[k] for k in ("width", "height")}
    if tool_name == BROWSER_NAVIGATE_TOOL:
        return {"url": _checked_url(arguments)}
    if tool_name == BROWSER_DOM_TOOL:
        return {"level": _checked_level(arguments)}
    if tool_name == BROWSER_SCREENSHOT_TOOL:
        return {}
    if tool_name in {BROWSER_BACK_TOOL, BROWSER_FORWARD_TOOL, BROWSER_RELOAD_TOOL}:
        return {}
    if tool_name == BROWSER_EVAL_TOOL:
        return {"expression": _checked_expression(arguments)}
    if tool_name == BROWSER_CLICK_TOOL:
        return {"ref": _required_str(arguments, "ref")}
    if tool_name in {BROWSER_FILL_TOOL, BROWSER_TYPE_TOOL}:
        return {
            "ref": _required_str(arguments, "ref"),
            "text": _required_str(arguments, "text"),
        }
    if tool_name == BROWSER_PRESS_TOOL:
        return {"key": _required_str(arguments, "key")}
    if tool_name == BROWSER_SELECT_TOOL:
        return {
            "ref": _required_str(arguments, "ref"),
            "value": _required_str(arguments, "value"),
        }
    if tool_name == BROWSER_SCROLL_TOOL:
        scroll: dict[str, Any] = {
            "direction": _checked_direction(arguments),
            "amount": _checked_amount(arguments),
        }
        ref = _optional_str(arguments, "ref")
        if ref:
            scroll["ref"] = ref
        return scroll
    if tool_name == BROWSER_HOVER_TOOL:
        return {"ref": _required_str(arguments, "ref")}
    return {
        "url_contains": _optional_str(arguments, "url_contains"),
        "text": _optional_str(arguments, "text"),
        "selector": _optional_str(arguments, "selector"),
        "timeout_ms": _checked_timeout_ms(arguments),
    }


# ---------------------------------------------------------------------------
# 参数校验
# ---------------------------------------------------------------------------


def _required_str(arguments: dict[str, Any], key: str) -> str:
    value = str(arguments.get(key) or "").strip()
    if not value:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"{key} 不能为空", status_code=422)
    return value


def _optional_str(arguments: dict[str, Any], key: str) -> str | None:
    value = arguments.get(key)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _checked_url(arguments: dict[str, Any]) -> str:
    """只放行 http/https，并在配了白名单时按主机名过滤。

    注意：这是**主机名**级别的检查，不做 DNS 解析后的 IP 校验。一个解析到
    `127.0.0.1` 的公网域名仍能穿过这里——真正的出口管控要靠在 Chrome 前面挂代理。

    反斜杠单独拒绝：浏览器按 WHATWG 把 `\\` 当成 `/`，而 `urlsplit` 不会。
    `https://evil\\@allowed.example/` 在 Python 里 hostname 是 `allowed.example`，
    Chrome 实际访问的却是 `evil`——白名单会被整条绕过。
    """
    url = _required_str(arguments, "url")
    if "\\" in url:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "网址里不能包含反斜杠",
            status_code=422,
        )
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


def _checked_expression(arguments: dict[str, Any]) -> str:
    """`eval_js` 的表达式：非空、且不超过 schema 的 4000 字符上限。"""
    expression = str(arguments.get("expression") or "")
    if not expression.strip():
        raise AppError(ErrorCode.VALIDATION_ERROR, "expression 不能为空", status_code=422)
    if len(expression) > 4000:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "expression 超过 4000 字符",
            status_code=422,
            details={"length": len(expression)},
        )
    return expression


def _checked_direction(arguments: dict[str, Any]) -> str:
    direction = str(arguments.get("direction") or "down").strip().lower()
    if direction not in SCROLL_DIRECTIONS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"direction 只能是 {'/'.join(SCROLL_DIRECTIONS)}",
            status_code=422,
            details={"direction": direction},
        )
    return direction


def _checked_amount(arguments: dict[str, Any]) -> int:
    raw = arguments.get("amount", 300)
    try:
        amount = int(raw)
    except (TypeError, ValueError) as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, "amount 必须是整数", status_code=422) from exc
    if amount < 1 or amount > 5000:
        raise AppError(ErrorCode.VALIDATION_ERROR, "amount 必须在 1..5000", status_code=422)
    return amount


def _checked_timeout_ms(arguments: dict[str, Any]) -> int:
    if not any(arguments.get(key) for key in ("url_contains", "text", "selector")):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "wait 至少要给 url_contains / text / selector 之一",
            status_code=422,
        )
    raw = arguments.get("timeout_ms", 10000)
    try:
        timeout_ms = int(raw)
    except (TypeError, ValueError) as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, "timeout_ms 必须是整数", status_code=422) from exc
    if timeout_ms < 100 or timeout_ms > 60000:
        raise AppError(ErrorCode.VALIDATION_ERROR, "timeout_ms 必须在 100..60000", status_code=422)
    return timeout_ms


# ---------------------------------------------------------------------------
# 跳转守卫
# ---------------------------------------------------------------------------


def _tabs_of(list_result: Any) -> tuple[list[str], str | None]:
    """从 `list_tabs` 的元数据里取「所有 URL」与「活动标签页 URL」。"""
    metadata = getattr(list_result, "metadata", None) or {}
    tabs = metadata.get("tabs") if isinstance(metadata, dict) else None
    if not isinstance(tabs, list):
        return [], None
    urls: list[str] = []
    active: str | None = None
    for tab in tabs:
        if not isinstance(tab, dict):
            continue
        url = str(tab.get("url") or "")
        if url:
            urls.append(url)
        if tab.get("active") and url:
            active = url
    if active is None and urls:
        active = urls[0]
    return urls, active


def _tab_url_allowed(url: str, hosts: tuple[str, ...]) -> bool:
    if "\\" in url:
        # Chrome 把反斜杠当路径分隔符，`/` 之前的整段都会被当成 authority 之外的
        # 东西；这种 URL 的主机名不能按 urlsplit 的结果相信。
        return False
    parts = urlsplit(url)
    if parts.scheme in {"about", "chrome"}:
        # 空白页 / 浏览器内部页不是「到达了某个站点」，不该拦。
        return True
    if parts.scheme not in {"http", "https"}:
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    return bool(host) and (not hosts or _host_allowed(host, hosts))


async def _after_action(session: Any, profile: str, tool_name: str) -> None:
    """动作之后：更新会话状态（面板可见），并复查所有标签页是否越界。

    查标签页是一次本地 HTTP 调用（Chrome 的 `/json`），毫秒级；即使没配白名单
    也照查，因为 `last_url` 是会话面板唯一的信息来源。
    """
    try:
        tabs = await session.list_tabs()
    except Exception as exc:
        # 查不到标签页就不能断言「页面没跳出去」：关会话而不是放行。
        logger.warning("浏览器标签页复查失败，关闭会话", exc_info=True)
        await sessions.close_session(profile)
        raise AppError(
            ErrorCode.POLICY_DENIED,
            "无法确认浏览器当前页面，已关闭会话",
            status_code=403,
        ) from exc

    urls, active = _tabs_of(tabs)
    await sessions.record_action(profile, action=tool_name, url=active)

    hosts = allowed_hosts()
    violations = [url for url in urls if not _tab_url_allowed(url, hosts)]
    if not violations:
        return
    logger.warning(
        "浏览器跳转到不允许的页面，关闭会话",
        extra={"fields": {"profile": profile, "urls": violations[:5]}},
    )
    await sessions.close_session(profile)
    raise AppError(
        ErrorCode.POLICY_DENIED,
        f"页面跳转到了不允许的协议或主机，已关闭浏览器会话：{violations[0]}",
        status_code=403,
        details={"urls": violations[:5]},
    )


# ---------------------------------------------------------------------------
# 结果与产物
# ---------------------------------------------------------------------------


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
        "metrics": metrics.model_dump() if metrics is not None and hasattr(metrics, "model_dump") else metrics,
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
    "BROWSER_BACK_TOOL",
    "BROWSER_CLICK_TOOL",
    "BROWSER_DOM_TOOL",
    "BROWSER_EVAL_TOOL",
    "BROWSER_FILL_TOOL",
    "BROWSER_FORWARD_TOOL",
    "BROWSER_HOVER_TOOL",
    "BROWSER_NAVIGATE_TOOL",
    "BROWSER_PRESS_TOOL",
    "BROWSER_RELOAD_TOOL",
    "BROWSER_SCREENSHOT_TOOL",
    "BROWSER_SCROLL_TOOL",
    "BROWSER_SELECT_TOOL",
    "BROWSER_TOOLS",
    "BROWSER_TOOLS_DEFAULT",
    "BROWSER_TOOL_NAMES",
    "BROWSER_TYPE_TOOL",
    "BROWSER_WAIT_TOOL",
    "CONDITIONAL_TOOL_NAMES",
    "DOM_LEVELS",
    "SCROLL_DIRECTIONS",
    "WRITE_TOOL_NAMES",
    "browser_eval_js_enabled",
    "ensure_browser_tools",
    "run_browser_tool",
]
