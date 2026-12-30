"""AI 网关：配额闸门 → 选路 → 韧性 → 结算。

## 为什么要网关这一层

平台里"调用模型"这件事散落在五处：Agent 工具循环、记忆提炼、子代理、
定时任务、摘要压缩。今天它们各自调 `get_model_provider()`，
于是**配额看不见它们、失败没有兜底、换上游要改全局配置重启**。

网关把三件事收在一处，且**下层不知道上层存在**：

    调用方（只认逻辑模型 id）
        ↓
    Gateway：配额闸门 → 选路 → 重试/熔断 → 结算
        ↓
    Provider（只认 base_url + key + 协议，单次请求，不重试、不计配额）

Provider 保持"笨"是这套设计最重要的约束：重试涉及"是否已经吐过字"，
只有网关知道；配额涉及跨请求状态，也只有网关有。

## 重试的唯一合法边界

**还没有向客户端吐过任何字节**。一旦 yield 过内容，重试就会让客户端
看到重复或拼接错误的结果——那比直接失败糟糕得多。
所以：首 token 之前可以重试、可以换上游；首 token 之后一律直接失败。
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import random
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

from app.core import runtime_config
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.model_providers.anthropic_provider import AnthropicProvider
from app.services.model_providers.circuit import CircuitBreaker, get_circuit_breaker
from app.services.model_providers.model_connection import ModelConnection
from app.services.model_providers.model_gateway import (
    MockProvider,
    ModelProvider,
    ModelReply,
    OpenAICompatibleProvider,
    StreamDone,
    StreamEvent,
    get_model_provider,
)
from app.services.model_providers.ollama_provider import OllamaProvider
from app.services.model_providers.presets import PROVIDER_KINDS
from app.services.model_providers.provider_errors import RetryWait
from app.services.model_providers.registry import (
    Candidate,
    ProviderRegistry,
    ProviderSpec,
    get_registry,
)
from app.services.tooling.office.deck import deck_intent
from app.services.usage_reporting.hard_budget import BudgetReservation, reserve_hard_budget
from app.services.usage_reporting.model_governance import Governance
from app.services.usage_reporting.pricing import current_price_table
from app.services.usage_reporting.quota import (
    QuotaScope,
    estimate_input_tokens,
    estimate_tokens,
    release,
    reserve,
    settle,
)

logger = logging.getLogger(__name__)

# 上游状态码 → 能不能重试。
# 4xx 里除 429 外都是配置错（key 错、模型名错、能力不允许），重试只会把问题拖成超时。
RETRYABLE_STATUS = frozenset({429, 500, 502, 503})

# 剩余预算不足这么多秒就不再发起新尝试——发出去大概率也来不及。
MIN_REMAINING_SECONDS = 5.0
FIRST_RESPONSE_SECONDS = 60.0

# 退避上限（秒）
MAX_BACKOFF_SECONDS = 2.0

# 429 的 Retry-After 最长听多少秒（再长就把请求挂死了）
MAX_RETRY_AFTER_SECONDS = 5.0

# 上下文窗口要留一点余量：估算不是上游真实 tokenizer，贴着上限发必然有
# 一部分请求会被上游以 context_length 拒掉；换下一个候选比失败更划算。
CONTEXT_SAFETY_RATIO = 0.9


def is_retryable(exc: AppError) -> bool:
    """这个错误该不该重试。

    判定顺序很重要：**先看上游状态码**，再看本地状态码。
    provider 把上游 400 也包成 502 返回，不先看 provider_status 的话，
    所有 4xx 都会被当成可重试——那正是设计稿里点名要避免的。
    """
    details = exc.details if isinstance(exc.details, dict) else {}
    if details.get("provider_kind") == "quota":
        return False
    status = details.get("provider_status")
    if isinstance(status, int) and not isinstance(status, bool):
        return status in RETRYABLE_STATUS
    if exc.code == ErrorCode.MODEL_NOT_CONFIGURED:
        return False
    return exc.status_code in (502, 504)


def _backoff_seconds(attempt: int, exc: AppError) -> float:
    """退避时长：指数退避 + 抖动，429 时尊重 Retry-After。"""
    details = exc.details if isinstance(exc.details, dict) else {}
    retry_after = details.get("retry_after")
    if isinstance(retry_after, int) and not isinstance(retry_after, bool):
        return float(min(max(0, retry_after), MAX_RETRY_AFTER_SECONDS))
    base = settings.model_retry_backoff_ms / 1000
    delay = base * (2**attempt)
    # 抖动：避免多个并发请求同时退避、同时再撞上游。
    delay += random.uniform(0, base)
    return float(min(delay, MAX_BACKOFF_SECONDS))


def build_provider(spec, transport: Any | None = None, *, capability_for=None) -> ModelProvider:
    """按上游连接信息造一个 provider。"""
    if spec.kind == "openai_compatible":
        return OpenAICompatibleProvider(
            connection=ModelConnection(spec.base_url, spec.api_key, spec.timeout_seconds),
            transport=transport,
            # 视觉能力由网关按**该上游**判断过了（能力标记可以按 "上游/模型" 配置），
            # provider 内部再按全局配置查一遍会误杀。
            validate_vision=False,
            capability_for=capability_for,
        )
    if spec.kind == "ollama":
        return OllamaProvider(base_url=spec.base_url, timeout=spec.timeout_seconds, transport=transport)
    if spec.kind == "anthropic":
        return AnthropicProvider(
            base_url=spec.base_url,
            api_key=spec.api_key,
            timeout=spec.timeout_seconds,
            transport=transport,
            # 视觉能力由网关按**该上游**判断过了（能力标记可以按 "上游/模型" 配置），
            # provider 内部再按全局配置查一遍会误杀。
            validate_vision=False,
            capability_for=capability_for,
        )
    if spec.kind == "mock":
        return MockProvider()
    # **未知 kind 直接失败**：静默落 Mock 的症状是「模型一句话都不说」，
    # 与「上游类型写错了」之间没有任何线索，排查成本远高于报错。
    raise AppError(
        ErrorCode.INTERNAL_ERROR,
        f"未知的上游类型：{spec.kind}",
        status_code=500,
        details={"kind": spec.kind, "known_kinds": list(PROVIDER_KINDS)},
    )


class Gateway(ModelProvider):
    """模型调用的唯一入口。

    它本身就是一个 `ModelProvider`，所以任何接受 provider 的地方
    （包括 `services/conversations/summarizer.py`）都能直接换成网关，不改调用签名。
    """

    def __init__(
        self,
        *,
        scope: QuotaScope | None = None,
        run_id: str = "",
        registry: ProviderRegistry | None = None,
        breaker: CircuitBreaker | None = None,
        provider_override: ModelProvider | None = None,
        default_provider_factory: Callable[[], ModelProvider] | None = None,
        db: Any | None = None,
        transport: Any | None = None,
    ) -> None:
        self._scope = scope
        self._run_id = run_id
        self._registry = registry or get_registry()
        self._breaker = breaker or get_circuit_breaker()
        # 显式注入的 provider：唯一候选，不参与路由。
        # 测试用它替换上游；生产不用它。
        self._provider_override = provider_override
        # 兼容路径的 provider 由外部注入：既有测试替换
        # `agent_runtime.get_model_provider`，这个钩子必须还在。
        self._default_provider_factory = default_provider_factory
        # 配额读写用的会话。**与调用方共用**（见 services/usage_reporting/quota.py 的「事务边界」）：
        # 另开连接会跟调用方抢 SQLite 的写锁。
        self._db = db
        # HTTP 传输层注入点：测试用 MockTransport 拦截，不真正联网。
        self._transport = transport
        self._providers: dict[str, ModelProvider] = {}
        # 兼容路径的 provider 缓存（见 _provider_for）
        self._legacy_provider: ModelProvider | None = None
        self._deadline_at: float | None = None

    # ------------------------------------------------------------------
    # 对外
    # ------------------------------------------------------------------

    async def stream(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        failover_on_timeout: bool = False,
        notify_retry: bool = False,
    ) -> AsyncIterator[StreamEvent | RetryWait]:
        candidates = self._candidates(model)
        if not candidates:
            raise AppError(
                ErrorCode.MODEL_NOT_CONFIGURED,
                f"没有匹配「{model}」的上游路由，请检查 MODEL_ROUTES",
                status_code=424,
                details={"model": model},
            )

        deadline = settings.model_request_deadline_seconds or runtime_config.get_setting("model_timeout_seconds")
        agent_turn = failover_on_timeout and notify_retry
        self._deadline_at = time.monotonic() + max(1.0, deadline)

        est = estimate_tokens(messages)
        input_tokens = estimate_input_tokens(messages)
        governance = Governance(self._scope, input_tokens, max(0, est - input_tokens))
        candidates = governance.rank(candidates)
        hard_reservation = reserve_hard_budget(
            model=model,
            input_tokens=input_tokens,
            output_tokens=max(0, est - input_tokens),
        )
        try:
            reservation_id = self._reserve(est)
        except BaseException:
            if hard_reservation is not None:
                hard_reservation.release()
            raise

        first_error: AppError | None = None
        last_error: AppError | None = None
        skipped_all = True
        yielded = False
        sent = 0

        try:
            for index, candidate in enumerate(candidates):
                # 能力不满足的候选不是错误：换下一个。若整条链都不满足，
                # 最后用这次的不满足原因报错，至少告诉调用方为什么没得选。
                ineligible = self._ineligible(candidate, messages, input_tokens)
                if ineligible is not None:
                    last_error = ineligible
                    continue

                key = candidate.breaker_key
                if not self._breaker.allow(key):
                    last_error = AppError(
                        ErrorCode.MODEL_UNAVAILABLE,
                        f"上游 {candidate.provider_id} 暂时不可用（熔断中）",
                        status_code=503,
                        details={"provider_id": candidate.provider_id},
                    )
                    continue
                skipped_all = False

                provider = self._provider_for(candidate)
                candidate_tools = tools
                if any((tool.get("function") or {}).get("name") == "ppt.create_deck" for tool in tools or []):
                    capability = self._registry.capabilities_for(candidate.upstream_model, candidate.provider_id)
                    candidate_tools = deck_intent.routed_tools(tools, messages, capability)

                attempts = max(1, settings.model_retry_max_attempts)
                for attempt in range(max(2, attempts)):
                    if agent_turn and sent >= 2 and last_error is not None:
                        raise last_error
                    remaining = self._remaining()
                    if remaining is not None and remaining < MIN_REMAINING_SECONDS:
                        raise AppError(
                            ErrorCode.MODEL_TIMEOUT,
                            "模型请求超出总截止时间",
                            status_code=504,
                            details={
                                "provider_id": candidate.provider_id,
                                "model": model,
                                "turn_budget_exhausted": True,
                            },
                        )
                    charge = None
                    if governance.policy:
                        try:
                            charge = await governance.admit(candidate)
                        except AppError as exc:
                            if exc.code != ErrorCode.QUOTA_EXCEEDED:
                                raise
                            last_error = exc
                            break
                    try:
                        reply = None
                        try:
                            sent += 1
                            async for event in self._attempt(
                                provider,
                                candidate,
                                model=model,
                                messages=messages,
                                tools=candidate_tools,
                                remaining=remaining,
                                first_seconds=min(45.0, FIRST_RESPONSE_SECONDS)
                                if agent_turn
                                else FIRST_RESPONSE_SECONDS,
                            ):
                                if isinstance(event, StreamDone):
                                    reply = event.reply
                                    event = StreamDone(
                                        reply=dataclasses.replace(
                                            reply,
                                            provider_id=candidate.provider_id,
                                            usage_source=self._usage_source(reply),
                                        )
                                    )
                                yielded = True
                                if charge is not None and isinstance(event, StreamDone):
                                    # A consumer may stop reading as soon as it sees the final event.
                                    await asyncio.to_thread(charge.finish, reply, True)
                                    charge = None
                                yield event
                        finally:
                            if charge is not None:
                                await asyncio.to_thread(charge.finish, reply, yielded)
                        self._breaker.record_success(key)
                        self._settle(reservation_id, reply)
                        self._settle_hard(hard_reservation, model, reply)
                        return
                    except AppError as exc:
                        details = exc.details if isinstance(exc.details, dict) else {}
                        can_switch = failover_on_timeout and not yielded and index + 1 < len(candidates)
                        if agent_turn and sent >= 2:
                            can_switch = False
                            if not yielded:
                                self._breaker.record_failure(key)
                                raise
                        if details.get("first_response_timeout") and not yielded:
                            if notify_retry and (can_switch or attempt == 0):
                                yield RetryWait.after("timeout", 0)
                            if attempt == 0 and not can_switch:
                                continue
                            self._breaker.record_failure(key)
                            if can_switch:
                                first_error = first_error or exc
                                last_error = exc
                                break
                            raise AppError(
                                ErrorCode.MODEL_TIMEOUT,
                                "模型迟迟没有响应。已自动重试一次，仍未收到回复，请稍后再试或切换模型。",
                                status_code=504,
                                details=details,
                            ) from exc
                        if details.get("turn_budget_exhausted") or details.get("idle_timeout"):
                            raise
                        if exc.status_code in (408, 504) or details.get("provider_status") in (408, 504):
                            self._breaker.record_failure(key)
                            if can_switch:
                                if notify_retry:
                                    yield RetryWait.after("timeout", 0)
                                first_error = first_error or exc
                                last_error = exc
                                break
                            raise AppError(
                                ErrorCode.MODEL_TIMEOUT,
                                "模型响应超时，请手动继续",
                                status_code=504,
                                details=exc.details,
                            ) from exc
                        if yielded:
                            # 已经吐过内容：不能重试、不能换上游。
                            # 也不知道到底用了多少 token，按预留额结算。
                            raise
                        if not is_retryable(exc):
                            # 配置错，重试没用——但**换上游**可能有用，
                            # 所以记下来、继续走候选链。
                            first_error = first_error or exc
                            last_error = exc
                            break
                        self._breaker.record_failure(key)
                        first_error = first_error or exc
                        last_error = exc
                        if attempt + 1 < attempts:
                            delay = _backoff_seconds(attempt, exc)
                            kind = details.get("provider_kind")
                            if notify_retry and (agent_turn or (delay > 0 and kind in ("rate_limit", "busy"))):
                                yield RetryWait.after(
                                    kind if kind in ("rate_limit", "busy") else "connection", delay
                                )
                            await asyncio.sleep(delay)
                            continue
                        break

            # 候选链走完：要么全被熔断跳过，要么每条路都失败了。
            if skipped_all and last_error is not None:
                raise last_error
            error = first_error or last_error
            if error is None:
                raise AppError(
                    ErrorCode.MODEL_UNAVAILABLE,
                    "没有可用的模型上游",
                    status_code=503,
                )
            raise error
        except BaseException:
            # 客户端断流（GeneratorExit）等异常：预留不能泄漏。
            # 吐过字就不知道用了多少 token，按预留额结算；一个字都没吐就全额释放。
            if yielded:
                self._settle(reservation_id, None)
                self._settle_hard(hard_reservation, model, None)
            else:
                self._release(reservation_id)
                if hard_reservation is not None:
                    hard_reservation.release()
            raise

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    def _remaining(self) -> float | None:
        if self._deadline_at is None:
            return None
        return self._deadline_at - time.monotonic()

    def _candidates(self, model: str) -> tuple[Candidate, ...]:
        """这次请求的候选链。显式注入的 provider 是唯一候选。"""
        if self._provider_override is not None:
            spec = ProviderSpec(id="override", kind="override", legacy=True)
            return (Candidate(provider_id="override", upstream_model=model, spec=spec),)
        return self._registry.candidates(model)

    def _provider_for(self, candidate: Candidate) -> ModelProvider:
        if self._provider_override is not None:
            return self._provider_override
        spec = candidate.spec
        if spec.legacy:
            # 兼容路径：provider 由外部注入（既有测试替换
            # `agent_runtime.get_model_provider`）。
            # **必须缓存**：改造前运行时是「每次运行取一次 provider」，
            # 之后所有轮次复用同一个实例。这里每次都新建的话，注入的假件
            # 会在每轮重置状态（脚本化回复被清空），行为就变了。
            if self._legacy_provider is None:
                if self._default_provider_factory is not None:
                    self._legacy_provider = self._default_provider_factory()
                else:
                    self._legacy_provider = get_model_provider()
            return self._legacy_provider
        cached = self._providers.get(spec.id)
        if cached is not None:
            return cached
        provider = build_provider(
            spec,
            self._transport,
            capability_for=lambda model: self._registry.capabilities_for(model, spec.id),
        )
        self._providers[spec.id] = provider
        return provider

    def _ineligible(
        self,
        candidate: Candidate,
        messages: list[dict[str, Any]],
        input_tokens: int,
    ) -> AppError | None:
        """候选是否不满足这次请求；满足返回 None，不满足返回可跳过该候选的原因。"""
        if self._provider_override is not None:
            # 注入的 provider 自己知道怎么处理图片/上下文（测试替身），不在这里拦。
            return None

        if any(message.get("image_urls") for message in messages) and not self._registry.candidate_supports_vision(
            candidate
        ):
            return AppError(
                ErrorCode.VALIDATION_ERROR,
                "当前模型未启用图片输入",
                status_code=422,
                details={"provider_id": candidate.provider_id, "model": candidate.upstream_model},
            )

        capability = self._registry.capabilities_for(candidate.upstream_model, candidate.provider_id)
        limit = capability.max_input_tokens if capability is not None else None
        if limit and input_tokens > int(limit * CONTEXT_SAFETY_RATIO):
            return AppError(
                ErrorCode.VALIDATION_ERROR,
                "当前输入超出候选模型的上下文上限，没有可用上游",
                status_code=413,
                details={
                    "provider_id": candidate.provider_id,
                    "model": candidate.upstream_model,
                    "input_tokens": input_tokens,
                    "max_input_tokens": limit,
                },
            )
        return None

    async def _attempt(
        self,
        provider: ModelProvider,
        candidate: Candidate,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        remaining: float | None,
        first_seconds: float | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """一次尝试。**不重试**——重试的判断在调用方那一层。"""
        # 兼容只实现了 generate() 的 provider（既有测试注入点就是这种鸭子类型的假件）。
        # 网关自己也是一个 ModelProvider，所以 generate() 会绕回 stream()——
        # 这里必须绕开，否则注入的假件会因为没有 stream() 而炸。
        stream_fn = getattr(provider, "stream", None)
        first = asyncio.timeout(FIRST_RESPONSE_SECONDS if first_seconds is None else first_seconds)
        # `anext(stream, None)` 用 None 表示「上游这条流已经空了」，所以流与事件的
        # 类型都要能容纳 None；真正 yield 出去之前会把 None 剔掉。
        stream: AsyncIterator[StreamEvent | None] | None = None
        event: StreamEvent | None
        total = asyncio.timeout(remaining)
        try:
            async with total:
                async with first:
                    if stream_fn is None:
                        reply = await provider.generate(
                            model=candidate.upstream_model, messages=messages, tools=tools
                        )
                        event = StreamDone(reply=reply)
                    else:
                        upstream: AsyncIterator[StreamEvent | None] = aiter(
                            stream_fn(model=candidate.upstream_model, messages=messages, tools=tools)
                        )
                        stream = upstream
                        event = await anext(upstream, None)
                if event is None:
                    return
                yield event
                if stream is None:
                    return
                # Time only the upstream wait. Client backpressure must not count as model inactivity.
                idle = runtime_config.get_setting("model_idle_timeout_seconds")
                while True:
                    async with asyncio.timeout(idle if idle > 0 else None):
                        event = await anext(stream, None)
                    if event is None:
                        break
                    yield event
        except TimeoutError as exc:
            if first.expired():
                raise AppError(
                    ErrorCode.MODEL_TIMEOUT,
                    "等待模型首次响应超时",
                    status_code=504,
                    details={"provider_id": candidate.provider_id, "first_response_timeout": True},
                ) from exc
            if total.expired():
                raise AppError(
                    ErrorCode.MODEL_TIMEOUT,
                    "模型请求超出总截止时间",
                    status_code=504,
                    details={
                        "provider_id": candidate.provider_id,
                        "model": model,
                        "turn_budget_exhausted": True,
                    },
                ) from exc
            raise AppError(
                ErrorCode.MODEL_TIMEOUT,
                "模型响应流空闲超时，请稍后重试",
                status_code=504,
                details={"provider_id": candidate.provider_id, "idle_timeout": True},
            ) from exc

    @staticmethod
    def _usage_source(reply: ModelReply | None) -> str:
        """token 的来源：模型上报了才算 reported。"""
        if reply is None:
            return "reserved"
        if reply.prompt_tokens is None or reply.completion_tokens is None:
            return "reserved"
        return "reported"

    # -- 配额 ----------------------------------------------------------

    def _reserve(self, est_tokens: int) -> str | None:
        if self._scope is None or self._db is None:
            return None
        try:
            return reserve(
                self._db,
                self._scope,
                est_tokens=est_tokens,
                run_id=self._run_id,
            )
        except AppError:
            raise
        except Exception:
            logger.exception("quota reserve failed; continuing without quota")
            return None

    def _settle(self, reservation_id: str | None, reply: ModelReply | None) -> None:
        if reservation_id is None or self._db is None:
            return
        actual: int | None = None
        if reply is not None and reply.prompt_tokens is not None and reply.completion_tokens is not None:
            actual = reply.prompt_tokens + reply.completion_tokens
        try:
            settle(self._db, reservation_id, actual_tokens=actual)
        except Exception:
            logger.exception("quota settle failed")

    @staticmethod
    def _settle_hard(
        reservation: BudgetReservation | None,
        model: str,
        reply: ModelReply | None,
    ) -> None:
        if reservation is None:
            return
        actual_tokens: int | None = None
        actual_cost: int | None = None
        if reply is not None and reply.prompt_tokens is not None and reply.completion_tokens is not None:
            actual_tokens = reply.prompt_tokens + reply.completion_tokens
            actual_cost = current_price_table().cost_micros(
                model,
                reply.prompt_tokens,
                reply.completion_tokens,
            )
        reservation.settle(actual_tokens=actual_tokens, actual_cost_micros=actual_cost)

    def _release(self, reservation_id: str | None) -> None:
        if reservation_id is None or self._db is None:
            return
        try:
            release(self._db, reservation_id)
        except Exception:
            logger.exception("quota release failed")
