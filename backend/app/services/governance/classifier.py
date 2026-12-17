"""自动分级分类器（P2）：本地规则 / LLM 两种实现。

默认 `rules`，行为与 `sensitivity.suggest()` 完全一致；`llm` 用现有 AI 网关
调一次模型，要求它只返回 JSON，解析失败或模型不可用时**回退规则**。
这样“机器学习建议”是增强，不是新的单点故障。
"""

from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import Principal
from app.services.governance import sensitivity
from app.services.model_providers.gateway import Gateway
from app.services.model_providers.model_gateway import StreamDone, TextDelta
from app.services.usage_reporting.quota import QuotaScope

_PROMPT = """你是企业数据分级助手。只输出一个 JSON 对象，不要 Markdown、不要解释：
{"level":"L1|L2|L3|L4","reason":"一句话"}
L1=公开，L2=内部，L3=机密，L4=绝密。
只看文件名与正文片段，宁可给更严格的一级。"""

_LEVEL = re.compile(r"\b(L[1-4])\b")


def _parse_reply(text: str) -> tuple[str, str] | None:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return None
    try:
        payload = json.loads(match.group(0))
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    level = str(payload.get("level") or "").upper()
    if level not in sensitivity.LEVELS:
        found = _LEVEL.search(level)
        if not found:
            return None
        level = found.group(1)
    return level, str(payload.get("reason") or "模型建议")


async def _llm_suggest(
    db: Session,
    principal: Principal,
    *,
    name: str,
    text: str,
    default: str | None,
) -> sensitivity.Suggestion:
    model = settings.sensitivity_classifier_model or settings.model_name
    gateway = Gateway(
        scope=QuotaScope(key_id=principal.key_id, user_id=principal.user_id, tenant_id=principal.tenant_id),
        db=db,
    )
    messages = [
        {"role": "system", "content": _PROMPT},
        {
            "role": "user",
            "content": f"文件名：{name or '(无)'}\n正文片段：\n{(text or '')[:4000]}",
        },
    ]
    answer = ""
    try:
        async for event in gateway.stream(model=model, messages=messages):
            if isinstance(event, TextDelta):
                answer += event.text
            elif isinstance(event, StreamDone):
                answer = event.reply.text or answer
                break
    except Exception:  # noqa: BLE001 - 分类器失败不能阻断上传/打标
        fallback = sensitivity.suggest(name, text, default=default)
        return sensitivity.Suggestion(
            level=fallback.level,
            reasons=(*fallback.reasons, "模型分类失败，已回退规则"),
            matched=fallback.matched,
        )
    parsed = _parse_reply(answer)
    if parsed is None:
        fallback = sensitivity.suggest(name, text, default=default)
        return sensitivity.Suggestion(
            level=fallback.level,
            reasons=(*fallback.reasons, "模型输出无法解析，已回退规则"),
            matched=fallback.matched,
        )
    level, reason = parsed
    return sensitivity.Suggestion(level=level, reasons=(reason,), matched=True)


async def classify(
    db: Session,
    principal: Principal,
    *,
    name: str,
    text: str,
    default: str | None = None,
) -> dict[str, Any]:
    if settings.sensitivity_classifier == "llm":
        return (await _llm_suggest(db, principal, name=name, text=text, default=default)).as_dict()
    return sensitivity.suggest(name, text, default=default).as_dict()
