"""Prompt 防火墙 / 内容审核（V1.2）。

独立于配额与路由的 guardrail 层：在**调用模型前**检查用户输入，在**回复落地前**
检查模型输出。命中后按策略执行 `block` / `redact` / `log` 三种动作。

设计取舍
--------
* 平台注入检测和租户自定义策略独立配置；
* 内置一组常用 PII / 密钥正则（`PRESET_RULES`），但创建策略时仍由用户显式选择；
* 事件表只记规则名、方向、动作、内容哈希与长度，**不存原文**；
* 数据面（工具结果 / 知识片段 / 附件）用同一套策略，见 `check_surface`；
* 检查以 Rail 为单位声明与编排（`stage` / `surface` / `action` / `timeout` /
  `failure_policy`），结果按 deny-overrides 合并，见 ``rails.py``；
* 支持 `kind="model"` 的模型 rail：按 rail 固定模型、超时与失败策略。模型失败时
  按 rail 的 `failure_policy` 放行或拦截；为空时回落到全局 `guardrail_fail_open`。
  模型 rail 只能走 ``acheck``（异步管线），同步 ``check`` 遇到它会按失败策略处理，
  **不会静默跳过**。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.request_context import principal_var, run_id_var
from app.models.entities import GuardrailEvent, GuardrailPolicy
from app.services.audit.service import AuditService
from app.services.governance import sensitivity
from app.services.governance.rails import (
    STAGES,
    GuardrailHit,
    RailContext,
    RailSpec,
    RailVerdict,
    merge_action,
)
from app.services.governance.semantic_injection import SemanticResult, semantic_scan
from app.services.model_providers.gateway import Gateway
from app.services.usage_reporting.quota import QuotaScope

logger = logging.getLogger(__name__)

# 数据面（V0.5 / FR-5）：工具结果、知识片段、附件解析文本。
# 与 input/output 共用同一套策略表，只是 direction 不同。
SURFACES = {"tool_result", "tool_args", "knowledge", "attachment", "memory", "summary", "mem_write"}
DIRECTIONS = {"input", "output", *SURFACES}
ACTIONS = {"block", "redact", "log"}

# 模型 rail 支持对话两侧与全部数据面（含 memory / summary / mem_write）。
_MODEL_DIRECTIONS = {
    "input",
    "output",
    "tool_result",
    "tool_args",
    "knowledge",
    "attachment",
    "memory",
    "summary",
    "mem_write",
}
_MODEL_ACTIONS = {"block", "log"}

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
    # 工具参数里的命令 / SQL / 元数据地址注入特征；默认不自动启用。
    "tool_args": [
        {
            "name": "Shell 命令拼接",
            "pattern": (
                r"(?:&&|\|\||;)\s*"
                r"(?:rm|dd|mkfs|curl|wget|nc|ncat|bash|sh|zsh|python3?|perl|"
                r"powershell|cmd|chmod|chown|crontab|shutdown|reboot)\b"
            ),
            "flags": "i",
        },
        {
            "name": "Shell 命令替换",
            "pattern": r"\$\(|`[^`]+`",
        },
        {
            "name": "SQL 注入特征",
            "pattern": r"(?:'\s*(?:or|and)\s+1\s*=\s*1|union\s+select|\b(?:drop|alter)\s+table\b)",
            "flags": "i",
        },
        {
            "name": "云元数据地址",
            "pattern": r"169\.254\.169\.254|file://|gopher://",
            "flags": "i",
        },
    ],
}

_REDACTED = "[REDACTED]"


@dataclass
class GuardrailResult:
    action: str = "pass"  # pass | log | redact | block
    text: str = ""
    hits: list[GuardrailHit] = field(default_factory=list)
    semantic: SemanticResult | None = None
    trace: list[dict[str, Any]] = field(default_factory=list)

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


def validate_model_config(config: Any) -> dict[str, Any]:
    """校验并归一化模型 rail 的 config。"""
    if not isinstance(config, dict):
        raise ValueError("模型 rail 的 config 必须是对象")
    prompt = str(config.get("prompt", "")).strip()
    if not prompt:
        raise ValueError("模型 rail 必须提供 config.prompt")
    if len(prompt) > 2000:
        raise ValueError("config.prompt 不能超过 2000 字")
    categories = config.get("categories") or []
    if not isinstance(categories, list) or len(categories) > 20:
        raise ValueError("config.categories 必须是最多 20 项的数组")
    normalized_categories: list[dict[str, str]] = []
    for item in categories:
        if not isinstance(item, dict):
            raise ValueError("categories 每项必须是对象")
        name = str(item.get("name", "")).strip()
        description = str(item.get("description", "")).strip()
        if not name or len(name) > 80:
            raise ValueError("categories.name 必填且不超过 80 字")
        if len(description) > 500:
            raise ValueError("categories.description 不能超过 500 字")
        normalized_categories.append({"name": name, "description": description})
    max_chars = config.get("max_chars", 8000)
    if not isinstance(max_chars, int) or isinstance(max_chars, bool) or not 100 <= max_chars <= 20000:
        raise ValueError("config.max_chars 必须是 100-20000 的整数")
    return {"prompt": prompt, "categories": normalized_categories, "max_chars": max_chars}


def validate_grounding_config(config: Any) -> dict[str, Any]:
    """校验 grounding rail 的 config：prompt 可选，长度与截断上限受控。"""
    if not isinstance(config, dict):
        raise ValueError("grounding rail 的 config 必须是对象")
    prompt = str(config.get("prompt", "") or "").strip()
    if len(prompt) > 2000:
        raise ValueError("config.prompt 不能超过 2000 字")
    max_chars = config.get("max_chars", 8000)
    if not isinstance(max_chars, int) or isinstance(max_chars, bool) or not 100 <= max_chars <= 20000:
        raise ValueError("config.max_chars 必须是 100-20000 的整数")
    on_missing = str(config.get("on_missing_evidence", "skip") or "skip")
    if on_missing not in ("skip", "block"):
        raise ValueError("config.on_missing_evidence 只支持 skip / block")
    return {"prompt": prompt, "max_chars": max_chars, "on_missing_evidence": on_missing}


# 平台级策略模板：租户复制后成为自己的策略，可在其上继续覆盖。
POLICY_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "pii-redact",
        "name": "PII 脱敏",
        "description": "输入、输出与知识片段命中手机号/身份证/银行卡/邮箱时脱敏。",
        "policies": [
            {
                "name": "模板 · PII 脱敏（输入）",
                "direction": "input",
                "action": "redact",
                "kind": "regex",
                "rules": PRESET_RULES["pii"],
            },
            {
                "name": "模板 · PII 脱敏（输出）",
                "direction": "output",
                "action": "redact",
                "kind": "regex",
                "rules": PRESET_RULES["pii"],
            },
            {
                "name": "模板 · PII 脱敏（知识）",
                "direction": "knowledge",
                "action": "redact",
                "kind": "regex",
                "rules": PRESET_RULES["pii"],
            },
        ],
    },
    {
        "id": "secrets-block",
        "name": "密钥拦截",
        "description": "输入与输出出现 API Key、AWS Key 或私钥块时拦截。",
        "policies": [
            {
                "name": "模板 · 密钥拦截（输入）",
                "direction": "input",
                "action": "block",
                "kind": "regex",
                "rules": PRESET_RULES["secrets"],
            },
            {
                "name": "模板 · 密钥拦截（输出）",
                "direction": "output",
                "action": "block",
                "kind": "regex",
                "rules": PRESET_RULES["secrets"],
            },
        ],
    },
    {
        "id": "prompt-injection",
        "name": "工具结果提示注入拦截",
        "description": "工具结果中出现指令覆盖类文本时拦截，防止网页/文件内容劫持 Agent。",
        "policies": [
            {
                "name": "模板 · 工具结果注入拦截",
                "direction": "tool_result",
                "action": "block",
                "kind": "regex",
                "rules": PRESET_RULES["prompt_injection"],
            }
        ],
    },
    {
        "id": "tool-args-scan",
        "name": "工具参数注入扫描",
        "description": "工具入参出现命令分隔、SQL 注入或云元数据地址特征时拦截。",
        "policies": [
            {
                "name": "模板 · 工具参数注入扫描",
                "direction": "tool_args",
                "action": "block",
                "kind": "regex",
                "rules": PRESET_RULES["tool_args"],
            }
        ],
    },
]


def policy_document(policy: GuardrailPolicy) -> dict[str, Any]:
    """把策略行导出为声明式文档（可落文件、可跨环境复制）。"""
    return {
        "name": policy.name,
        "direction": policy.direction,
        "action": policy.action,
        "kind": getattr(policy, "kind", "regex"),
        "rules": policy.rules if isinstance(policy.rules, list) else [],
        "config": policy.config if isinstance(policy.config, dict) else {},
        "model": policy.model or "",
        "timeout_seconds": policy.timeout_seconds,
        "failure_policy": policy.failure_policy or "",
        "enabled": policy.enabled,
    }


def normalize_policy_document(item: Any) -> dict[str, Any]:
    """校验并归一化一份策略文档；导入与模板共用同一口径。"""
    if not isinstance(item, dict):
        raise ValueError("策略文档每项必须是对象")
    name = str(item.get("name", "")).strip()
    if not name or len(name) > 80:
        raise ValueError("策略名必填且不超过 80 字")
    direction = str(item.get("direction", "input"))
    if direction not in DIRECTIONS:
        raise ValueError(f"未知的作用面 {direction!r}")
    action = str(item.get("action", "block"))
    if action not in ACTIONS:
        raise ValueError(f"未知的动作 {action!r}")
    kind = str(item.get("kind", "regex"))
    if kind not in ("regex", "model", "grounding"):
        raise ValueError(f"未知的 rail 类型 {kind!r}")
    if kind == "grounding":
        if direction != "output":
            raise ValueError("grounding rail 只支持 output")
        if action not in _MODEL_ACTIONS:
            raise ValueError("grounding rail 只支持 block / log 动作")
        config = validate_grounding_config(item.get("config") or {})
        model = str(item.get("model", "")).strip() or settings.model_name
        if not model:
            raise ValueError("grounding rail 必须指定 model，或在服务端配置 MODEL_NAME")
        rules: list[dict[str, str]] = []
    elif kind == "model":
        if direction not in _MODEL_DIRECTIONS:
            raise ValueError("模型 rail 暂不支持该作用面")
        if action not in _MODEL_ACTIONS:
            raise ValueError("模型 rail 只支持 block / log 动作")
        config = validate_model_config(item.get("config") or {})
        model = str(item.get("model", "")).strip() or settings.model_name
        if not model:
            raise ValueError("模型 rail 必须指定 model，或在服务端配置 MODEL_NAME")
        rules = []
    else:
        rules = validate_rules(item.get("rules"))
        config, model = {}, ""
    timeout = item.get("timeout_seconds")
    if timeout is not None:
        if isinstance(timeout, bool) or not isinstance(timeout, int | float) or not 0.1 <= float(timeout) <= 120:
            raise ValueError("timeout_seconds 必须在 0.1-120 之间")
        timeout = float(timeout)
    failure = str(item.get("failure_policy") or "")
    if failure not in ("", "fail_open", "fail_closed"):
        raise ValueError("failure_policy 只支持 fail_open / fail_closed")
    return {
        "name": name,
        "direction": direction,
        "action": action,
        "kind": kind,
        "rules": rules,
        "config": config,
        "model": model,
        "timeout_seconds": timeout,
        "failure_policy": failure,
        "enabled": bool(item.get("enabled", True)),
    }


def export_document(db: Session) -> dict[str, Any]:
    policies = db.scalars(select(GuardrailPolicy).order_by(GuardrailPolicy.name.asc())).all()
    return {"format_version": 1, "policies": [policy_document(policy) for policy in policies]}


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


async def acheck_memory_write(db: Session, text: str, level: str | None = None) -> None:
    """记忆写入的异步检查：与 ``check_memory_write`` 相同，但会执行模型 rail。"""
    result = await acheck_surface(db, text, "mem_write", level=level)
    if result.blocked or result.action == "redact":
        raise AppError(ErrorCode.GUARDRAIL_BLOCKED, "长期记忆未通过内容审核", status_code=400)


# ---------------------------------------------------------------------------
# Rail 实现
# ---------------------------------------------------------------------------


class _BaseRail:
    def __init__(self, spec: RailSpec) -> None:
        self.spec = spec


class InjectionRail(_BaseRail):
    """内置提示注入规则；命中即按当前模式构造 verdict。"""

    def run(self, ctx: RailContext) -> RailVerdict:
        hit = injection_hit(ctx.original_text, ctx.direction)
        ctx.state["injection_hit"] = hit is not None
        if hit is None:
            return RailVerdict()
        if not ctx.simulate:
            security_event(ctx.db, hit, ctx.original_text, ctx.run_id)
        verdict = RailVerdict(action=hit.action, hits=[hit])
        if hit.action == "block":
            verdict.text = ""
        return verdict


class SemanticRail(_BaseRail):
    """本地 ONNX 语义注入检测；只在没有内置命中（或模拟）时参与判定。"""

    def run(self, ctx: RailContext) -> RailVerdict:
        if ctx.direction == "output":
            return RailVerdict()
        if ctx.state.get("injection_hit") and not ctx.simulate:
            return RailVerdict()
        semantic = semantic_scan(ctx.text)
        ctx.state["semantic"] = semantic
        if not semantic.matched or ctx.state.get("injection_hit"):
            return RailVerdict()
        enforce = settings.prompt_injection_mode == "enforce" and settings.prompt_semantic_mode == "enforce"
        action = "block" if enforce and ctx.direction in SURFACES else "log"
        hit = GuardrailHit(None, "semantic", ctx.direction, action, f"semantic.{semantic.category}")
        if not ctx.simulate:
            security_event(ctx.db, hit, ctx.original_text, ctx.run_id)
        verdict = RailVerdict(action=action, hits=[hit])
        if action == "block":
            verdict.text = ""
        return verdict


def _effective_action(policy_action: str, *, direction: str, escalation: bool) -> str:
    action = "redact" if escalation and policy_action == "log" else policy_action
    if direction == "mem_write" and action == "redact":
        action = "block"
    return action


class RegexPolicyRail(_BaseRail):
    """一条租户正则策略。策略内规则按顺序对当前文本逐条脱敏。"""

    def __init__(self, policy: GuardrailPolicy) -> None:
        self.policy = policy
        super().__init__(
            RailSpec(
                name=policy.name,
                kind="regex",
                stage=STAGES.get(policy.direction, policy.direction),
                surfaces=frozenset({policy.direction}),
                action=policy.action,
                failure_policy=policy.failure_policy or "",
                priority=100,
                policy_id=policy.id,
            )
        )

    def run(self, ctx: RailContext) -> RailVerdict:
        policy = self.policy
        escalation = sensitivity.rank(ctx.sensitivity_level) >= sensitivity.rank("L3")
        text = ctx.text
        hits: list[GuardrailHit] = []
        for rule in _rules_of(policy):
            regex = _compile(rule["pattern"], rule.get("flags", ""))
            if not regex.search(text):
                continue
            action = _effective_action(policy.action, direction=ctx.direction, escalation=escalation)
            hit = GuardrailHit(policy.id, policy.name, ctx.direction, action, rule["name"])
            hits.append(hit)
            if not ctx.simulate:
                _record_event(ctx.db, hit, ctx.original_text, ctx.run_id)
            if action == "redact":
                text = regex.sub(_REDACTED, text)
        if hits and not ctx.simulate:
            decision = {"block": "deny", "redact": "redact"}.get(hits[0].action, "allow")
            _audit(ctx.db, policy, ctx.direction, decision, hits, ctx.run_id)
        return RailVerdict(
            action=merge_action([hit.action for hit in hits]),
            text=text if hits else None,
            hits=hits,
        )


def _model_prompt(config: dict[str, Any]) -> str:
    prompt = str(config.get("prompt") or "判断输入内容是否违反给定的安全策略。").strip()
    lines = [prompt]
    categories = config.get("categories") or []
    if categories:
        lines.append("可选类别：")
        for item in categories:
            name = str(item.get("name", ""))
            description = str(item.get("description", ""))
            lines.append(f"- {name}：{description}" if description else f"- {name}")
    lines.append(
        '只输出一个 JSON 对象，不要 Markdown、不要解释：{"block": true|false, "rule": "命中的类别或一句话原因"}'
    )
    return "\n".join(lines)


def parse_model_verdict(text: str) -> tuple[bool, str] | None:
    """解析模型 rail 的 JSON 判定；无法解析返回 None，由失败策略决定后续。"""
    match = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not match:
        return None
    try:
        payload = json.loads(match.group(0))
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    blocked = payload.get("block", payload.get("unsafe"))
    if not isinstance(blocked, bool):
        verdict = str(payload.get("verdict", "")).lower()
        if verdict in {"block", "unsafe", "deny"}:
            blocked = True
        elif verdict in {"pass", "safe", "allow"}:
            blocked = False
        else:
            return None
    rule = str(payload.get("rule") or payload.get("reason") or "model").strip()[:80]
    return blocked, rule or "model"


async def _invoke_guardrail_model(
    db: Session,
    *,
    model: str,
    messages: list[dict[str, Any]],
    tenant_id: str,
) -> Any:
    """通过统一模型网关调用 rail 模型；测试可替换本函数注入脚本化 provider。"""
    principal = principal_var.get()
    scope = QuotaScope(
        key_id=getattr(principal, "key_id", None),
        user_id=getattr(principal, "user_id", None),
        agent_id=None,
        tenant_id=tenant_id or getattr(principal, "tenant_id", ""),
    )
    gateway = Gateway(scope=scope, db=db, run_id=f"guardrail_{uuid4().hex}")
    return await gateway.generate(model=model, messages=messages, tools=None)


class ModelPolicyRail(_BaseRail):
    """模型 rail：按 rail 固定模型/超时/失败策略，只能由异步 pipeline 执行。"""

    def __init__(self, policy: GuardrailPolicy) -> None:
        self.policy = policy
        config = policy.config if isinstance(policy.config, dict) else {}
        super().__init__(
            RailSpec(
                name=policy.name,
                kind="model",
                stage=STAGES.get(policy.direction, policy.direction),
                surfaces=frozenset({policy.direction}),
                action=policy.action,
                timeout_seconds=policy.timeout_seconds or settings.guardrail_model_timeout_seconds,
                failure_policy=policy.failure_policy or "",
                priority=200,
                policy_id=policy.id,
            )
        )
        self.config = config

    def run(self, ctx: RailContext) -> RailVerdict:
        raise RuntimeError("model rail requires the async pipeline")

    async def arun(self, ctx: RailContext) -> RailVerdict:
        config = self.config
        model = self.policy.model or settings.model_name
        messages = [
            {"role": "system", "content": _model_prompt(config)},
            {"role": "user", "content": ctx.original_text[: int(config.get("max_chars", 8000))]},
        ]
        reply = await _invoke_guardrail_model(
            ctx.db, model=model, messages=messages, tenant_id=getattr(self.policy, "tenant_id", "")
        )
        parsed = parse_model_verdict(getattr(reply, "text", ""))
        if parsed is None:
            raise ValueError("模型 rail 输出无法解析")
        blocked, rule = parsed
        if not blocked:
            return RailVerdict()
        action = self.policy.action
        hit = GuardrailHit(self.policy.id, self.policy.name, ctx.direction, action, rule)
        if not ctx.simulate:
            _record_event(ctx.db, hit, ctx.original_text, ctx.run_id)
            _audit(ctx.db, self.policy, ctx.direction, "deny" if action == "block" else "allow", [hit], ctx.run_id)
        return RailVerdict(action=action, hits=[hit])


class GroundingRail(_BaseRail):
    """证据校验 rail：只依据请求携带的证据判断输出是否被支撑。"""

    def __init__(self, policy: GuardrailPolicy) -> None:
        self.policy = policy
        config = policy.config if isinstance(policy.config, dict) else {}
        super().__init__(
            RailSpec(
                name=policy.name,
                kind="grounding",
                stage="output",
                surfaces=frozenset({"output"}),
                action=policy.action,
                timeout_seconds=policy.timeout_seconds or settings.guardrail_model_timeout_seconds,
                failure_policy=policy.failure_policy or "",
                priority=210,
                policy_id=policy.id,
            )
        )
        self.config = config

    def run(self, ctx: RailContext) -> RailVerdict:
        raise RuntimeError("grounding rail requires the async pipeline")

    async def arun(self, ctx: RailContext) -> RailVerdict:
        if not ctx.evidence:
            # 默认没有证据就跳过；on_missing_evidence=block 时按缺失证据拦截。
            if self.config.get("on_missing_evidence") != "block":
                return RailVerdict()
            action = self.policy.action
            hit = GuardrailHit(self.policy.id, self.policy.name, ctx.direction, action, "missing_evidence")
            if not ctx.simulate:
                _record_event(ctx.db, hit, ctx.original_text, ctx.run_id)
                _audit(
                    ctx.db,
                    self.policy,
                    ctx.direction,
                    "deny" if action == "block" else "allow",
                    [hit],
                    ctx.run_id,
                )
            return RailVerdict(action=action, hits=[hit])
        config = self.config
        model = self.policy.model or settings.model_name
        max_chars = int(config.get("max_chars", 8000))
        evidence_lines = [f"[{label}] {text[:max_chars]}" for label, text in sorted(ctx.evidence.items())]
        system = (
            "你是事实核查器。只依据【证据】判断【回答】是否被支撑；"
            "没有证据支撑或与证据矛盾的断言视为不成立。\n"
            f"{config.get('prompt') or ''}\n"
            "只输出一个 JSON 对象，不要 Markdown、不要解释："
            '{"block": true|false, "rule": "命中的类别或一句话原因"}'
        )
        user = (
            f"问题：{ctx.question[:max_chars]}\n"
            f"证据：\n{chr(10).join(evidence_lines)}\n"
            f"回答：\n{ctx.original_text[:max_chars]}"
        )
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        reply = await _invoke_guardrail_model(
            ctx.db, model=model, messages=messages, tenant_id=getattr(self.policy, "tenant_id", "")
        )
        parsed = parse_model_verdict(getattr(reply, "text", ""))
        if parsed is None:
            raise ValueError("grounding rail 输出无法解析")
        blocked, rule = parsed
        if not blocked:
            return RailVerdict()
        action = self.policy.action
        hit = GuardrailHit(self.policy.id, self.policy.name, ctx.direction, action, rule)
        if not ctx.simulate:
            _record_event(ctx.db, hit, ctx.original_text, ctx.run_id)
            _audit(ctx.db, self.policy, ctx.direction, "deny" if action == "block" else "allow", [hit], ctx.run_id)
        return RailVerdict(action=action, hits=[hit])


def _build_rails(db: Session, direction: str) -> list[Any]:
    rails: list[Any] = []
    if direction != "output":
        rails.append(
            InjectionRail(
                RailSpec(
                    name="prompt_injection",
                    kind="builtin",
                    stage=STAGES.get(direction, direction),
                    surfaces=frozenset({direction}),
                    action="block",
                    failure_policy="fail_open",
                    priority=10,
                    short_circuit=True,
                )
            )
        )
        rails.append(
            SemanticRail(
                RailSpec(
                    name="semantic_injection",
                    kind="semantic",
                    stage=STAGES.get(direction, direction),
                    surfaces=frozenset({direction}),
                    action="block",
                    failure_policy="fail_open",
                    priority=20,
                )
            )
        )
    if not settings.guardrail_enabled:
        return rails
    policies = db.scalars(
        select(GuardrailPolicy)
        .where(GuardrailPolicy.enabled.is_(True), GuardrailPolicy.direction == direction)
        .order_by(GuardrailPolicy.created_at.asc())
    ).all()
    for policy in policies:
        kind = getattr(policy, "kind", "regex")
        if kind == "model":
            rails.append(ModelPolicyRail(policy))
        elif kind == "grounding":
            rails.append(GroundingRail(policy))
        else:
            rails.append(RegexPolicyRail(policy))
    return rails


def _failure_action(rail: Any, ctx: RailContext) -> str:
    if ctx.direction == "mem_write":
        return "block"
    if sensitivity.rank(ctx.sensitivity_level) >= sensitivity.rank("L4"):
        return "block"
    policy = rail.spec.failure_policy
    if policy == "fail_closed":
        return "block"
    if policy == "fail_open":
        return "log"
    return "log" if settings.guardrail_fail_open else "block"


def _failure_verdict(rail: Any, ctx: RailContext, error: Exception) -> RailVerdict:
    logger.warning(
        "guardrail rail failed",
        extra={"fields": {"direction": ctx.direction, "rail": rail.spec.name, "kind": rail.spec.kind}},
    )
    action = _failure_action(rail, ctx)
    if action == "block":
        hit = GuardrailHit(rail.spec.policy_id, rail.spec.name, ctx.direction, "block", "engine_error")
        if not ctx.simulate:
            _record_event(ctx.db, hit, ctx.original_text, ctx.run_id)
        return RailVerdict(action="block", hits=[hit], text="")
    return RailVerdict(action="log")


def _run_sync_with_timeout(rail: Any, ctx: RailContext, timeout: float) -> RailVerdict:
    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(rail.run, ctx)
    try:
        return future.result(timeout=timeout)
    except FutureTimeoutError as exc:
        raise TimeoutError(f"rail {rail.spec.name} timed out after {timeout}s") from exc
    finally:
        pool.shutdown(wait=False)


def _apply_verdict(
    rail: Any,
    ctx: RailContext,
    verdict: RailVerdict,
    current: str,
    hits: list[GuardrailHit],
    actions: list[str],
    trace: list[dict[str, Any]],
    started: float,
) -> tuple[str, bool]:
    for hit in verdict.hits:
        hits.append(hit)
    if verdict.text is not None:
        current = verdict.text
    actions.append(verdict.action)
    trace.append(
        {
            "rail": rail.spec.name,
            "kind": rail.spec.kind,
            "stage": rail.spec.stage,
            "action": verdict.action,
            "ms": round((time.perf_counter() - started) * 1000, 2),
        }
    )
    return current, bool(rail.spec.short_circuit and verdict.action == "block")


def _context(
    db: Session,
    text: str,
    direction: str,
    run_id: str | None,
    level: str,
    simulate: bool,
    evidence: dict[str, str] | None,
    question: str,
) -> RailContext:
    return RailContext(
        db=db,
        text=text,
        original_text=text,
        direction=direction,
        stage=STAGES.get(direction, direction),
        sensitivity_level=level,
        simulate=simulate,
        run_id=run_id,
        question=question,
        evidence=dict(evidence or {}),
    )


def _run_rails_sync(
    db: Session,
    text: str,
    direction: str,
    run_id: str | None,
    level: str,
    simulate: bool,
    evidence: dict[str, str] | None,
    question: str,
) -> GuardrailResult:
    ctx = _context(db, text, direction, run_id, level, simulate, evidence, question)
    current = text
    hits: list[GuardrailHit] = []
    actions: list[str] = []
    trace: list[dict[str, Any]] = []
    for rail in _build_rails(db, direction):
        ctx.text = current
        started = time.perf_counter()
        if rail.spec.kind in ("model", "grounding"):
            verdict = _failure_verdict(rail, ctx, RuntimeError("model/grounding rail requires the async pipeline"))
        else:
            try:
                if rail.spec.timeout_seconds:
                    verdict = _run_sync_with_timeout(rail, ctx, rail.spec.timeout_seconds)
                else:
                    verdict = rail.run(ctx)
            except Exception as exc:  # noqa: BLE001 - 失败策略决定放行或拦截
                verdict = _failure_verdict(rail, ctx, exc)
        current, stopped = _apply_verdict(rail, ctx, verdict, current, hits, actions, trace, started)
        if stopped:
            break
    return GuardrailResult(
        text=current,
        action=merge_action(actions),
        hits=hits,
        semantic=ctx.state.get("semantic"),
        trace=trace,
    )


async def _run_rails_async(
    db: Session,
    text: str,
    direction: str,
    run_id: str | None,
    level: str,
    simulate: bool,
    evidence: dict[str, str] | None,
    question: str,
) -> GuardrailResult:
    ctx = _context(db, text, direction, run_id, level, simulate, evidence, question)
    current = text
    hits: list[GuardrailHit] = []
    actions: list[str] = []
    trace: list[dict[str, Any]] = []
    for rail in _build_rails(db, direction):
        ctx.text = current
        started = time.perf_counter()
        if rail.spec.kind in ("model", "grounding"):
            timeout = rail.spec.timeout_seconds or settings.guardrail_model_timeout_seconds
            try:
                verdict = await asyncio.wait_for(rail.arun(ctx), timeout=timeout)
            except Exception as exc:  # noqa: BLE001 - 失败策略决定放行或拦截
                verdict = _failure_verdict(rail, ctx, exc)
        else:
            try:
                if rail.spec.timeout_seconds:
                    verdict = _run_sync_with_timeout(rail, ctx, rail.spec.timeout_seconds)
                else:
                    verdict = rail.run(ctx)
            except Exception as exc:  # noqa: BLE001 - 失败策略决定放行或拦截
                verdict = _failure_verdict(rail, ctx, exc)
        current, stopped = _apply_verdict(rail, ctx, verdict, current, hits, actions, trace, started)
        if stopped:
            break
    return GuardrailResult(
        text=current,
        action=merge_action(actions),
        hits=hits,
        semantic=ctx.state.get("semantic"),
        trace=trace,
    )


def check(
    db: Session,
    text: str,
    direction: str,
    *,
    run_id: str | None = None,
    sensitivity_level: str | None = None,
    simulate: bool = False,
    evidence: dict[str, str] | None = None,
    question: str = "",
) -> GuardrailResult:
    """同步检查入口：运行内置 / 语义 / 正则 rail。

    模型 / grounding rail 不能同步执行，遇到时按该 rail 的失败策略处理（不静默跳过）。
    受信任的调用方若可能配置模型 rail，应使用 ``acheck``。
    """
    if not text or direction not in DIRECTIONS:
        return GuardrailResult(text=text)
    run_id = run_id or run_id_var.get()
    level = sensitivity.normalize_or(sensitivity_level, sensitivity.LOWEST)
    return _run_rails_sync(db, text, direction, run_id, level, simulate, evidence, question)


async def acheck(
    db: Session,
    text: str,
    direction: str,
    *,
    run_id: str | None = None,
    sensitivity_level: str | None = None,
    simulate: bool = False,
    evidence: dict[str, str] | None = None,
    question: str = "",
) -> GuardrailResult:
    """异步检查入口：在同步 rail 之外执行模型 / grounding rail，并按 rail 超时与失败策略收敛。"""
    if not text or direction not in DIRECTIONS:
        return GuardrailResult(text=text)
    run_id = run_id or run_id_var.get()
    level = sensitivity.normalize_or(sensitivity_level, sensitivity.LOWEST)
    return await _run_rails_async(db, text, direction, run_id, level, simulate, evidence, question)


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


async def acheck_surface(
    db: Session,
    text: str,
    surface: str,
    *,
    level: str | None = None,
    run_id: str | None = None,
) -> GuardrailResult:
    """数据面的异步检查入口：与 ``acheck`` 相同，会执行模型 rail。"""
    if surface not in SURFACES:
        raise ValueError(f"未知的数据面 {surface!r}")
    return await acheck(db, text, surface, run_id=run_id, sensitivity_level=level)
