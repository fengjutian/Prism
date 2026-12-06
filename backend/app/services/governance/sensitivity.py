"""数据分级（L1–L4）的原语：级别比较、默认值、运行时上下文与审计。

## 为什么单独一层

RBAC 回答「这个角色能不能读知识库」，ABAC 回答「这个人能不能读**这一个**知识库」，
但它们都不知道「这份文档有多敏感」。没有级别这一维，外发白名单只能按目的地一刀切
（`security.md` 里写明的「对发送到同一目的地的所有负载统一生效」），内容检查也只能
一刀切地脱敏。这个模块提供**唯一的一套级别语义**，让授权、外发、内容检查、
导出、留存五层用同一种语言判定。

## 三条不变量

1. **只升不降（自动判定时）**：继承、派生、会话累积一律取最大值。降级必须是人显式
   操作，走 `write:policy` 并留审计（否则误标一次就永远纠不回来）。
2. **开关关闭时逐字节等价于现状**：`sensitivity_enabled=false` 时 `effective()` 恒为
   L1，所有判定短路放行——存量部署升级不产生任何行为差异。
3. **未标不等于放行**：开关打开后，未标级别的资源按租户默认级别处理，
   而不是当作「没有级别所以不限制」。

## 级别定义

| 级别 | 名称 | 含义 |
|---|---|---|
| L1 | 公开 | 已对外发布 |
| L2 | 内部 | 仅员工可见 |
| L3 | 机密 | 泄露造成实质损失 |
| L4 | 绝密 | 泄露可能致命或涉法 |

四级是**固定枚举**（而不是租户自定义列表）：级别要参与比较、要能跨资源排序，
一旦允许租户增删，`max()` 的语义、外发矩阵的比较、审计里的历史值都会失序。
租户可以改的是**每级的展示名称**与默认级别，见 `docs/features/governance/information-confidentiality.md` §11。
"""

from __future__ import annotations

import logging
import re
from contextvars import ContextVar, Token
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.request_context import principal_var
from app.services.audit.service import AuditService

logger = logging.getLogger(__name__)

# 有序枚举：顺序即严格程度。新增级别必须追加在末尾并把语义写进文档。
LEVELS: tuple[str, ...] = ("L1", "L2", "L3", "L4")

LABELS: dict[str, str] = {
    "L1": "公开",
    "L2": "内部",
    "L3": "机密",
    "L4": "绝密",
}

_RANK: dict[str, int] = {level: index for index, level in enumerate(LEVELS)}

# 未标级别、或开关关闭时的取值。L1 表示「不额外限制」。
LOWEST = "L1"
# 默认上限：没有显式下调时，任何主体/目的地都可以处理到绝密。
HIGHEST = "L4"

# 当前运行的数据级别。由 AgentRuntime 在构建上下文后按会话级别设置，
# 外发检查与工具网关读它——模型网关的调用点拿不到会话对象，上下文变量是
# 不把 sensitivity 透传进每一层调用的最省做法。
_current_level: ContextVar[str] = ContextVar("sensitivity_current_level", default=LOWEST)


# ---------------------------------------------------------------------------
# 开关与默认值
# ---------------------------------------------------------------------------


def enabled() -> bool:
    """分级管控是否开启。

    走 `settings` 代理（`core/runtime_config.py`），因此支持租户级覆盖与热生效：
    运维显式设置的环境变量优先级最高，其次是界面上的租户配置。
    """
    return bool(settings.sensitivity_enabled)


def default_level() -> str:
    """租户默认级别：没有显式打标的资源按它处理。

    这里**不走 `normalize`**：`normalize` 在空值时会回头问 `default_level`，
    两者互相调用会递归。配置值直接按枚举判定，非法值回落到 L1。
    """
    raw = str(settings.default_sensitivity or "").strip().upper()
    return raw if raw in _RANK else LOWEST


# ---------------------------------------------------------------------------
# 比较
# ---------------------------------------------------------------------------


def normalize(value: str | None) -> str:
    """把外部输入规范成合法级别；非法值 422，不做静默降级。

    静默降级比报错更危险：客户以为标了 L4，实际存成了 L1。
    """
    if value is None or str(value).strip() == "":
        return default_level()
    text = str(value).strip().upper()
    if text not in _RANK:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"未知的数据级别 {value!r}（可选：{' / '.join(LEVELS)}）",
            status_code=422,
        )
    return text


def normalize_or(value: str | None, fallback: str) -> str:
    """宽松版本：非法值回落到 `fallback`，用于配置解析（不该让一个坏配置把服务打挂）。"""
    try:
        return normalize(value)
    except AppError:
        return fallback


def rank(level: str | None) -> int:
    """级别序号；未知值按最低级处理（调用方应先用 `normalize` 校验输入）。"""
    return _RANK.get(str(level or "").upper(), 0)


def max_level(*values: str | None) -> str:
    """取最严者。空值忽略；全空时返回最低级。

    这是继承与累积的唯一规则：文档继承知识库、片段继承文档、会话累积消息、
    产物继承输入——一律取 max，绝不取 min，也不允许下游「降级放行」。
    """
    best = LOWEST
    for value in values:
        if not value:
            continue
        candidate = str(value).upper()
        if _RANK.get(candidate, -1) > _RANK[best]:
            best = candidate
    return best


def describe(level: str | None) -> str:
    """给人看的文案，例如 `L3（机密）`。"""
    normalized = normalize_or(level, LOWEST)
    return f"{normalized}（{LABELS[normalized]}）"


def effective(value: str | None) -> str:
    """开关关闭时一切都是 L1；打开后才返回真实级别。

    所有判定都必须经过这里，避免某条路径忘了看开关。
    """
    if not enabled():
        return LOWEST
    return normalize_or(value, default_level())


def exceeds(level: str | None, ceiling: str | None) -> bool:
    """`level` 是否超过 `ceiling`（允许的上限）。"""
    return rank(effective(level)) > rank(normalize_or(ceiling, HIGHEST))


def require_within(level: str | None, ceiling: str | None, *, what: str = "数据") -> None:
    """超过上限即拒绝。

    用 403 + 稳定错误码，而不是 422：这是策略拒绝，不是请求格式错误，
    客户端应当把它当成「换目的地/换数据」而不是「改参数」。
    """
    if not exceeds(level, ceiling):
        return
    raise AppError(
        ErrorCode.POLICY_DENIED,
        f"{what}级别 {describe(level)} 超过允许上限 {describe(ceiling)}",
        status_code=403,
        details={"sensitivity": normalize_or(level, LOWEST), "ceiling": normalize_or(ceiling, HIGHEST)},
    )


# ---------------------------------------------------------------------------
# 运行上下文
# ---------------------------------------------------------------------------


def run_level() -> str:
    """当前运行的数据级别；没有设置时是最低级。"""
    return _current_level.get()


def set_run_level(level: str | None) -> Token:
    """进入一次运行：把级别压入上下文。返回的 token 必须交回 `reset_run_level`。"""
    return _current_level.set(effective(level))


def reset_run_level(token: Token) -> None:
    try:
        _current_level.reset(token)
    except (ValueError, RuntimeError):  # 跨任务 reset：忽略，宁可留高不降
        logger.debug("sensitivity context reset skipped")


# ---------------------------------------------------------------------------
# 审计
# ---------------------------------------------------------------------------

ACTION_SET = "sensitivity.set"
ACTION_DOWNGRADE = "sensitivity.downgrade"


def actor_of() -> str:
    principal = principal_var.get()
    if principal is None:
        return "system"
    if principal.is_anonymous:
        return "anonymous"
    return f"key:{principal.key_id}"


def record_change(
    db: Session,
    *,
    resource_type: str,
    resource_id: str,
    old: str | None,
    new: str | None,
    reason: str | None = None,
) -> None:
    """记录一次级别变更。**只记元数据**，不记资源内容。

    降级单独用 `sensitivity.downgrade`：它能回答「谁在什么时候把机密降成了公开」，
    这是审计最该被问到的问题之一。

    不在这里 commit：调用方通常正处在资源更新的事务里，
    由它一并提交，避免「审计落库了但资源没改」的半状态。
    """
    before = normalize_or(old, LOWEST)
    after = normalize_or(new, LOWEST)
    if before == after:
        return
    AuditService(db).record(
        action=ACTION_DOWNGRADE if rank(after) < rank(before) else ACTION_SET,
        actor=actor_of(),
        resource=f"{resource_type}:{resource_id}",
        decision="allow",
        detail={
            "resource_type": resource_type,
            "resource_id": resource_id,
            "from": before,
            "to": after,
            "reason": (reason or "")[:500] or None,
        },
    )


# ---------------------------------------------------------------------------
# Agent 能力上限
# ---------------------------------------------------------------------------


def ensure_agent_cap(cap: str | None, level: str | None) -> None:
    """Agent 只能处理不超过自己上限的数据。

    存在的意义：把「这个 Agent 会接触什么级别的数据」变成可声明、可审计的属性，
    而不是靠人记住「财务 Agent 不要去回答公开咨询」。
    """
    if not enabled():
        return
    require_within(level, cap or HIGHEST, what="本次运行的数据")


# ---------------------------------------------------------------------------
# 下载管控（FR-6）
# ---------------------------------------------------------------------------

ACTION_DOWNLOAD = "artifact.download"


def l4_download_allowed() -> bool:
    """L4 产物是否允许下载到本地（默认否，租户级开关）。"""
    return bool(settings.sensitivity_l4_download)


def guard_download(
    db: Session,
    *,
    resource_type: str,
    resource_id: str,
    level: str | None,
    what: str = "产物",
) -> str:
    """下载前的级别闸门：L4 默认禁止，L3+ 留审计。返回生效级别。

    **为什么 L4 默认禁止下载**：绝密数据一旦落到员工本地，平台的所有后续控制
    （水印、审计、撤销共享）都失效了。平台内预览仍然允许——那是受控环境。
    需要下载时由租户显式打开 `SENSITIVITY_L4_DOWNLOAD`，这是一个刻意的摩擦。

    **为什么只对 L3+ 记审计**：公开/内部数据的下载量太大，全记会让审计表
    变成第二份下载日志；而 L3 起的每一次外带都该能回答「谁、什么时候、拿了什么」。
    审计只记级别、大小与哈希，不记内容。
    """
    effective_level = effective(level)
    if not enabled():
        return effective_level

    if rank(effective_level) >= rank("L4") and not l4_download_allowed():
        AuditService(db).record(
            action=ACTION_DOWNLOAD,
            actor=actor_of(),
            resource=f"{resource_type}:{resource_id}",
            decision="deny",
            reason=f"{what}为绝密（L4），默认禁止下载",
            detail={"resource_type": resource_type, "resource_id": resource_id, "sensitivity": effective_level},
        )
        # 拒绝也要单独提交：随后抛 403，未提交的审计会随回滚消失。
        db.commit()
        raise AppError(
            ErrorCode.POLICY_DENIED,
            f"{what}为绝密（L4），默认禁止下载；需要下载请在「数据分级」中显式开启",
            status_code=403,
            details={"sensitivity": effective_level, "resource_type": resource_type},
        )

    if rank(effective_level) >= rank("L3"):
        AuditService(db).record(
            action=ACTION_DOWNLOAD,
            actor=actor_of(),
            resource=f"{resource_type}:{resource_id}",
            decision="allow",
            reason=f"下载{what}",
            detail={"resource_type": resource_type, "resource_id": resource_id, "sensitivity": effective_level},
        )
        db.commit()
    return effective_level


# ---------------------------------------------------------------------------
# P2：规则式自动分级建议
# ---------------------------------------------------------------------------

# 只做“建议”，不自动落库；命中原因必须能解释，避免黑盒打标。
_SUGGEST_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "L4",
        re.compile(r"绝密|top\s*secret|最高机密|并购|收购要约|未公开财报|private\s*key"),
        "绝密/并购/私钥类关键词",
    ),
    (
        "L3",
        re.compile(r"机密|confidential|合同|预算|财务|薪酬|客户名单|身份证|源代码|投标|数据库"),
        "机密/合同/财务类关键词",
    ),
    (
        "L2",
        re.compile(r"内部|internal|会议纪要|设计稿|报价|方案|草稿"),
        "内部/过程材料类关键词",
    ),
)
_MAX_SCAN_CHARS = 8000


@dataclass(frozen=True)
class Suggestion:
    level: str
    reasons: tuple[str, ...]
    matched: bool

    def as_dict(self) -> dict[str, object]:
        return {"level": self.level, "reasons": list(self.reasons), "matched": self.matched}


def suggest(name: str, text: str, *, default: str | None = None) -> Suggestion:
    """按文件名 + 正文前 8K 字符给一个级别建议。

    规则从高到低匹配，取最严格的一级；多个关键词命中时把所有原因都带上。
    这是**建议**，不是判定：调用方仍需人工确认或显式打标。
    """
    fallback = normalize_or(default, default_level())
    haystack = f"{name or ''}\n{(text or '')[:_MAX_SCAN_CHARS]}"
    matched_level = fallback
    reasons: list[str] = []
    for level, pattern, reason in _SUGGEST_RULES:
        if pattern.search(haystack):
            reasons.append(f"{level}: {reason}")
            if rank(level) > rank(matched_level):
                matched_level = level
    return Suggestion(level=matched_level, reasons=tuple(reasons), matched=bool(reasons))
