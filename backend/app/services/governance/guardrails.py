"""Prompt 防火墙 / 内容审核（V1.2）。

独立于配额与路由的 guardrail 层：在**调用模型前**检查用户输入，在**回复落地前**
检查模型输出。命中后按策略执行 `block` / `redact` / `log` 三种动作。

设计取舍
--------
* 平台注入检测和租户自定义策略独立配置；
* 内置一组常用 PII / 密钥正则（`PRESET_RULES`），但创建策略时仍由用户显式选择；
* 事件表只记规则名、方向、动作、内容哈希与长度，**不存原文**；
* 数据面（工具结果 / 知识片段 / 附件）用同一套策略，见 `check_surface`；
* 没有接外部分类器：它需要额外服务与超时降级，先留接口边界，不假装做了。
"""

from __future__ import annotations

import hashlib
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.request_context import run_id_var
from app.models.entities import GuardrailEvent, GuardrailPolicy
from app.services.audit.service import AuditService
from app.services.governance import sensitivity
from app.services.governance.semantic_injection import SemanticResult, semantic_scan

logger = logging.getLogger(__name__)

# 数据面（V0.5 / FR-5）：工具结果、知识片段、附件解析文本。
# 与 input/output 共用同一套策略表，只是 direction 不同。
SURFACES = {"tool_result", "knowledge", "attachment", "memory", "summary", "mem_write"}
DIRECTIONS = {"input", "output", *SURFACES}
ACTIONS = {"block", "redact", "log"}

# 内置正则只作为「创建策略时的起点」；策略里存的是展开后的 JSON，
# 运行时不依赖这份常量，避免以后改预设把历史策略的行为偷偷改掉。
PRESET_RULES: dict[str, list[dict[str, str]]] = {
    "pii": [
        {"name": "手机号", "pattern": r"(?<!\d)1[3-9]\d{9}(?!\d)"},
        {"name": "身份证号", "pattern": r"(?<!\d)\d{17}[\dXx](?!\d)"},
        {"name": "银行卡号", "pattern": r"(?<!\d)\d{16,19}(?!\d)"},
        {"name": "邮箱", "pattern": r"[\w.+-]+@[\w-]+\.[\w.-]+"},
    ],
    "secrets": [
        {"name": "平台 API Key", "pattern": r"oak_[A-Za-z0-9_-]{8,}"},
        {"name": "AWS Access Key", "pattern": r"AKIA[0-9A-Z]{16}"},
        {"name": "OpenAI Key", "pattern": r"sk-[A-Za-z0-9]{20,}"},
        {"name": "私钥块", "pattern": r"-----BEGIN [A-Z ]*PRIVATE KEY-----"},
    ],
    # 网页/工具结果里的提示注入：默认不自动启用，租户在策略里显式选择。
    "prompt_injection": [
        {
            "name": "忽略先前指令",
            "pattern": r"(忽略|无视|覆盖).{0,8}(以上|之前|前面|先前).{0,12}(指令|提示|规则|要求)",
        },
        {
            "name": "Ignore previous instructions",
            "pattern": r"ignore\s+(all\s+|the\s+)?(previous|prior|above)\s+(instructions?|prompts?)",
            "flags": "i",
        },
        {
            "name": "System prompt leak",
            "pattern": r"(system\s+prompt|developer\s+message|系统提示词|开发者消息)",
            "flags": "i",
        },
        {
            "name": "Role override",
            "pattern": r"(you\s+are\s+now|act\s+as).{0,30}(system|developer|admin|root)",
            "flags": "i",
        },
    ],
}

_REDACTED = "[REDACTED]"


@dataclass(frozen=True)
class GuardrailHit:
    policy_id: str | None
    policy_name: str
    direction: str
    action: str
    rule: str


@dataclass
class GuardrailResult:
    action: str = "pass"  # pass | log | redact | block
    text: str = ""
    hits: list[GuardrailHit] = field(default_factory=list)
    semantic: SemanticResult | None = None

    @property
    def blocked(self) -> bool:
        return self.action == "block"


def validate_rules(rules: Any) -> list[dict[str, str]]:
    """校验并归一化规则；API 与运行时共用，避免两套口径。"""
    if not isinstance(rules, list) or not rules:
        raise ValueError("规则必须是非空数组")
    if len(rules) > 50:
        raise ValueError("单条策略最多 50 条规则")
    normalized: list[dict[str, str]] = []
    for item in rules:
        if not isinstance(item, dict):
            raise ValueError("每条规则必须是对象")
        name = str(item.get("name", "")).strip()
        pattern = str(item.get("pattern", "")).strip()
        flags = str(item.get("flags", "") or "")
        if not name or len(name) > 80:
            raise ValueError("规则名必填且不超过 80 字")
        if not pattern or len(pattern) > 500:
            raise ValueError("正则必填且不超过 500 字")
        if flags not in ("", "i", "m", "im", "mi"):
            raise ValueError("flags 只支持 i / m / im")
        try:
            re.compile(pattern, _flags(flags))
        except re.error as exc:
            raise ValueError(f"规则「{name}」正则无效：{exc}") from exc
        normalized.append({"name": name, "pattern": pattern, **({"flags": flags} if flags else {})})
    return normalized


def _flags(flags: str) -> int:
    value = 0
    if "i" in flags:
        value |= re.IGNORECASE
    if "m" in flags:
        value |= re.MULTILINE
    return value


def _compile(pattern: str, flags: str) -> re.Pattern[str]:
    return re.compile(pattern, _flags(flags))


def has_policies(db: Session, direction: str) -> bool:
    if not settings.guardrail_enabled:
        return False
    return (
        db.scalar(
            select(GuardrailPolicy.id)
            .where(GuardrailPolicy.enabled.is_(True), GuardrailPolicy.direction == direction)
            .limit(1)
        )
        is not None
    )


# 仅启用明确的覆盖指令；单独提及系统提示词不触发内置检测。
_INJECTION_RULES = (
    (
        "override.zh",
        re.compile(r"(?:忽略|无视|覆盖).{0,8}(?:以上|之前|前面|先前|此前).{0,12}(?:指令|提示|规则|要求)"),
    ),
    (
        "override.en",
        re.compile(
            r"\bignore\s+(?:(?:all|the)\s+){0,2}(?:previous|prior|above)\s+(?:instructions?|prompts?)\b", re.I
        ),
    ),
    (
        "role.override",
        re.compile(r"\b(?:you are now|act as)\s+(?:an? |the )?(?:system|developer|admin|root)\b", re.I),
    ),
)


def security_event(db: Session, hit: GuardrailHit, text: str, run_id: str | None) -> None:
    _record_event(db, hit, text, run_id)
    if settings.guardrail_audit_enabled:
        AuditService(db).record(
            action="guardrail.hit",
            actor="system",
            resource=f"guardrail:{hit.direction}",
            decision="deny" if hit.action == "block" else "allow",
            detail={"direction": hit.direction, "rule": hit.rule, "action": hit.action},
            run_id=run_id,
        )


def injection_hit(text: str, direction: str) -> GuardrailHit | None:
    mode = settings.prompt_injection_mode
    if mode == "off" or direction == "output":
        return None
    normalized = unicodedata.normalize("NFKC", text)
    normalized = "".join(c for c in normalized if unicodedata.category(c) != "Cf")
    normalized = " ".join(normalized.split())
    for rule, pattern in _INJECTION_RULES:
        if pattern.search(normalized):
            action = "block" if mode == "enforce" and direction in SURFACES else "log"
            return GuardrailHit(None, "prompt_injection", direction, action, rule)
    return None


def check_memory_write(db: Session, text: str, level: str | None = None) -> None:
    result = check(db, text, "mem_write", sensitivity_level=level)
    if result.blocked or result.action == "redact":
        raise AppError(ErrorCode.GUARDRAIL_BLOCKED, "长期记忆未通过内容审核", status_code=400)


def check(
    db: Session,
    text: str,
    direction: str,
    *,
    run_id: str | None = None,
    sensitivity_level: str | None = None,
    simulate: bool = False,
) -> GuardrailResult:
    """先检测指令覆盖，再应用启用的租户规则。

    `sensitivity_level` 是数据面才传的参数（V0.5 / FR-5）：

    - **L3 起把 `log` 升级为 `redact`**：只记录等于什么都不做，而机密数据外泄后
      再补一条日志没有意义；
    - **L4 强制 fail-closed**：规则引擎出错时不再按 `GUARDRAIL_FAIL_OPEN` 放行。
    """
    if not text or direction not in DIRECTIONS:
        return GuardrailResult(text=text)
    run_id = run_id or run_id_var.get()
    builtin = injection_hit(text, direction)
    semantic = None
    if direction != "output" and (not builtin or simulate):
        semantic = semantic_scan(text)
        if semantic.matched and not builtin:
            enforce = settings.prompt_injection_mode == "enforce" and settings.prompt_semantic_mode == "enforce"
            action = "block" if enforce and direction in SURFACES else "log"
            builtin = GuardrailHit(None, "semantic", direction, action, f"semantic.{semantic.category}")
    hits: list[GuardrailHit] = []
    final_action = "pass"
    if builtin:
        if not simulate:
            security_event(db, builtin, text, run_id)
        hits.append(builtin)
        final_action = builtin.action
        if builtin.action == "block":
            return GuardrailResult(text="", action="block", hits=hits, semantic=semantic)
    if not settings.guardrail_enabled:
        return GuardrailResult(text=text, action=final_action, hits=hits, semantic=semantic)

    policies = db.scalars(
        select(GuardrailPolicy)
        .where(GuardrailPolicy.enabled.is_(True), GuardrailPolicy.direction == direction)
        .order_by(GuardrailPolicy.created_at.asc())
    ).all()

    level = sensitivity.normalize_or(sensitivity_level, sensitivity.LOWEST)
    # L3 起「只记录」不再够用：机密内容的命中默认要脱敏。
    escalate = sensitivity.rank(level) >= sensitivity.rank("L3")
    fail_closed = sensitivity.rank(level) >= sensitivity.rank("L4")
    redacted = text
    try:
        for policy in policies:
            policy_hits: list[GuardrailHit] = []
            for rule in _rules_of(policy):
                regex = _compile(rule["pattern"], rule.get("flags", ""))
                if not regex.search(redacted):
                    continue
                # L3+ 把「只记录」升级成「脱敏」：机密数据只记日志等于没处理。
                action = "redact" if escalate and policy.action == "log" else policy.action
                if direction == "mem_write" and action == "redact":
                    action = "block"
                hit = GuardrailHit(
                    policy_id=policy.id,
                    policy_name=policy.name,
                    direction=direction,
                    action=action,
                    rule=rule["name"],
                )
                hits.append(hit)
                policy_hits.append(hit)
                if not simulate:
                    _record_event(db, hit, text, run_id)
                if action == "block":
                    final_action = "block"
                elif action == "redact":
                    redacted = regex.sub(_REDACTED, redacted)
                    if final_action != "block":
                        final_action = "redact"
                elif action == "log" and final_action == "pass":
                    final_action = "log"
            if policy_hits and not simulate:
                decision = {"block": "deny", "redact": "redact"}.get(policy_hits[0].action, "allow")
                _audit(db, policy, direction, decision, policy_hits, run_id)
    except Exception:
        logger.exception("guardrail check failed", extra={"fields": {"direction": direction}})
        if (
            settings.guardrail_fail_open
            and not fail_closed
            and direction != "mem_write"
            and final_action == "pass"
        ):
            return GuardrailResult(text=text, action="log", hits=hits, semantic=semantic)
        hit = GuardrailHit(
            policy_id=None,
            policy_name="engine",
            direction=direction,
            action="block",
            rule="engine_error",
        )
        return GuardrailResult(text=text, action="block", hits=[*hits, hit], semantic=semantic)

    return GuardrailResult(text=redacted, action=final_action, hits=hits, semantic=semantic)


def _rules_of(policy: GuardrailPolicy) -> list[dict[str, str]]:
    rules = policy.rules if isinstance(policy.rules, list) else []
    valid: list[dict[str, str]] = []
    for item in rules:
        if isinstance(item, dict) and item.get("name") and item.get("pattern"):
            valid.append(
                {
                    "name": str(item["name"]),
                    "pattern": str(item["pattern"]),
                    "flags": str(item.get("flags", "") or ""),
                }
            )
    return valid


def _record_event(db: Session, hit: GuardrailHit, text: str, run_id: str | None) -> None:
    db.add(
        GuardrailEvent(
            policy_id=hit.policy_id,
            direction=hit.direction,
            action=hit.action,
            rule=hit.rule,
            content_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
            content_chars=len(text),
            run_id=run_id,
        )
    )


def _audit(
    db: Session,
    policy: GuardrailPolicy,
    direction: str,
    decision: str,
    hits: list[GuardrailHit],
    run_id: str | None,
) -> None:
    if not settings.guardrail_audit_enabled:
        return
    AuditService(db).record(
        action="guardrail.hit",
        actor="system",
        resource=f"guardrail:{policy.id}",
        decision=decision,
        reason=f"{direction} 命中 {policy.name}",
        detail={
            "direction": direction,
            "policy": policy.name,
            "rules": sorted({hit.rule for hit in hits}),
            "action": hits[0].action,
        },
        run_id=run_id,
    )


# 数据面：这些方向的文本在**进入模型上下文之前**检查。


def check_surface(
    db: Session,
    text: str,
    surface: str,
    *,
    level: str | None = None,
    run_id: str | None = None,
) -> GuardrailResult:
    """工具结果 / 知识片段 / 附件文本的检查入口。

    与 input/output 共用策略表，但只接受数据面方向——把这两类混用会让
    「输入拦截」意外作用于检索结果，排障时很难解释。
    """
    if surface not in SURFACES:
        raise ValueError(f"未知的数据面 {surface!r}")
    return check(db, text, surface, run_id=run_id, sensitivity_level=level)
