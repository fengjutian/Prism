"""上游清单与路由规则。

## 为什么模型名要经过一层映射

`Agent.model` 存的是**逻辑模型 id**（"gpt-4o" / "qwen-plus"），
真正发到哪个上游、用什么真实模型名，由这里的路由规则决定。
这样换上游不用改数据也不用重启，历史 `runs.model` 的语义也不会漂移。

## 配置只走环境变量

上游清单（`MODEL_PROVIDERS`）与路由规则（`MODEL_ROUTES`）都是运维配置，
**不接受 API 写入**：能写凭据就等于能把上游账号交出去。
数据库里只放非敏感的配额。

## 规则匹配：精确 > 前缀 > 通配

设计稿写的是「按声明顺序首个命中生效」，但同一份文档的验收清单写的是
「精确 > 前缀 > `*`」。两者不一致时按**后者**实现，理由是它不会因为
规则书写顺序的差别而改变结果：`{"match": "*"}` 放在哪里都只是兜底。
同一优先级内仍按声明顺序。

## 兼容

`MODEL_PROVIDERS` 为空时，用旧的 `MODEL_PROVIDER` / `MODEL_BASE_URL` /
`MODEL_API_KEY` / `OLLAMA_BASE_URL` 合成**一个**等价上游，行为与今天一致。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from app.core.config import ProviderConfig, RouteConfig, settings
from app.core.errors import AppError, ErrorCode
from app.core.model_capabilities import ModelCapabilities
from app.services.model_providers.local_catalog import (
    LOCAL_PREFIX,
    catalog_capabilities,
    configured_failover_policy,
    model_alias,
    provider_key,
    public_record,
    records,
)
from app.services.model_providers.presets import PROVIDER_KINDS, is_known_kind, preset_by_id

logger = logging.getLogger(__name__)

# 合成上游的固定 id。它不会与用户配置的 id 冲突（配置里用不到它）。
LEGACY_PROVIDER_ID = "default"


@dataclass(frozen=True)
class ProviderSpec:
    """一个上游的连接信息。"""

    id: str
    kind: str
    base_url: str = ""
    # 密钥不进 repr：打日志、抛异常时不能顺手带出去。
    api_key: str = field(default="", repr=False)
    timeout_seconds: float = 90.0
    # 这个上游的默认模型名；路由规则里没写 model 时用它。
    default_model: str = ""
    # True 表示这是「用旧配置合成」的上游：provider 实例由外部注入，
    # 因为旧行为由 get_model_provider() 决定（测试会替换它）。
    legacy: bool = False

    @property
    def supports_vision(self) -> bool:
        """这个上游的实现能不能吃图片。

        只有 OpenAI 兼容层与 Anthropic 适配器在代码里处理了 image_urls；
        Ollama 那条路径没有实现图片输入，所以这里按 kind 判断而不是按配置猜测。
        """
        return self.kind in {"openai_compatible", "anthropic"}

    def masked(self) -> dict[str, Any]:
        """对外展示用的形态：密钥只留首尾各 4 位。"""
        if not self.api_key:
            return {"api_key": None}
        if len(self.api_key) <= 8:
            return {"api_key": "***"}
        return {"api_key": f"{self.api_key[:4]}***{self.api_key[-4:]}"}


@dataclass(frozen=True)
class FallbackSpec:
    """候选链上的一级备选。"""

    provider: str
    model: str = ""


@dataclass(frozen=True)
class ModelRoute:
    """一条路由规则。"""

    match: str
    provider: str
    model: str = ""
    fallbacks: tuple[FallbackSpec, ...] = ()

    @property
    def specificity(self) -> int:
        """匹配优先级：精确 2 > 前缀 1 > 通配 0。"""
        if self.match == "*":
            return 0
        if self.match.endswith("*"):
            return 1
        return 2

    def matches(self, logical_model: str) -> bool:
        if self.match == "*":
            return True
        if self.match.endswith("*"):
            return logical_model.startswith(self.match[:-1])
        return logical_model == self.match


@dataclass(frozen=True)
class Candidate:
    """一次尝试的上游选择。"""

    provider_id: str
    upstream_model: str
    spec: ProviderSpec

    @property
    def breaker_key(self) -> str:
        """熔断按 (上游, 真实模型) 维度统计，不是按逻辑模型。"""
        return f"{self.provider_id}:{self.upstream_model}"


class ProviderRegistry:
    """上游清单 + 路由规则的只读视图。"""

    def __init__(
        self,
        providers: dict[str, ProviderSpec],
        routes: tuple[ModelRoute, ...],
    ) -> None:
        self._providers = providers
        self._routes = routes

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------

    def provider_ids(self) -> tuple[str, ...]:
        return tuple(self._providers)

    def provider_specs(self) -> tuple[ProviderSpec, ...]:
        """全部上游（只读视图用）。"""
        return tuple(self._providers.values())

    def provider_spec(self, provider_id: str) -> ProviderSpec | None:
        return self._providers.get(provider_id)

    def routes(self) -> tuple[ModelRoute, ...]:
        return self._routes

    def route_for(self, logical_model: str) -> ModelRoute | None:
        """命中的路由规则；一条都没命中时返回 None。"""
        matches = [
            route
            for route in self._routes
            if route.matches(logical_model)
            and (not logical_model.startswith(LOCAL_PREFIX) or route.match == logical_model)
        ]
        if not matches:
            return None
        # 精确 > 前缀 > 通配；同优先级按声明顺序（routes 已按声明顺序排好）。
        best = max(route.specificity for route in matches)
        for route in matches:
            if route.specificity == best:
                return route
        return None

    def candidates(self, logical_model: str) -> tuple[Candidate, ...]:
        """候选链：主上游 + fallback。"""
        route = self.route_for(logical_model)
        if route is None:
            return ()
        chain: list[Candidate] = []
        primary = self._candidate(route.provider, route.model, logical_model)
        if primary is not None:
            chain.append(primary)
        for fallback in route.fallbacks:
            candidate = self._candidate(fallback.provider, fallback.model, logical_model)
            if candidate is not None:
                chain.append(candidate)
        return tuple(chain)

    def _candidate(self, provider_id: str, model: str, logical_model: str) -> Candidate | None:
        spec = self._providers.get(provider_id)
        if spec is None:
            # 启动期校验过，运行期走到这里说明配置被热改了——跳过而不是崩。
            logger.warning("route references unknown provider", extra={"fields": {"provider": provider_id}})
            return None
        upstream_model = model or spec.default_model or logical_model
        return Candidate(provider_id=provider_id, upstream_model=upstream_model, spec=spec)

    # ------------------------------------------------------------------
    # 能力标记
    # ------------------------------------------------------------------

    def capabilities_for(self, logical_model: str, provider_id: str | None = None) -> ModelCapabilities | None:
        """按 "目录库 → provider/model → model" 的顺序查能力标记。

        同一个逻辑 id 出现在两个上游时，光看 model id 分不清是哪一个的能力，
        因此允许按 "上游/模型" 精确配置；没配就回落到旧的按 model id 查。

        **目录库优先**：目录库里存的能力是这台机器上显式配下来的，
        比环境变量里的默认标记更贴近实际。目录里没配才回落，
        **环境变量那条路径的行为逐字节不变**。
        """
        if provider_id:
            if provider_id.startswith(LOCAL_PREFIX):
                # 只有目录库里的供应商才查目录：环境变量配置的供应商
                # 走的是另一条路径，不能被目录库的读影响。
                catalog = catalog_capabilities(provider_id, logical_model)
                if catalog is not None:
                    return catalog
            scoped = settings.model_capabilities.get(f"{provider_id}/{logical_model}")
            if scoped is not None:
                return scoped
        capability = settings.model_capabilities.get(logical_model)
        if capability is not None:
            return capability
        return self._preset_capabilities(provider_id, logical_model)

    @staticmethod
    def _preset_capabilities(provider_id: str | None, logical_model: str) -> ModelCapabilities | None:
        """Catalog 和 env 都没配时，采用已知供应商预设的安全默认。"""
        if not provider_id:
            return None
        catalog_id = provider_id[len(LOCAL_PREFIX) :] if provider_id.startswith(LOCAL_PREFIX) else provider_id
        preset = preset_by_id(catalog_id)
        if preset is None or logical_model not in preset.models:
            return None
        return preset.capabilities

    def supports_vision(self, logical_model: str, provider_id: str | None = None) -> bool:
        capability = self.capabilities_for(logical_model, provider_id)
        if capability is None or not capability.vision or not capability.chat_eligible:
            return False
        if provider_id:
            spec = self._providers.get(provider_id)
            return spec is not None and spec.supports_vision
        # 没给上游时只能沿用全局判断（今天的行为）。
        return settings.model_provider == "openai_compatible"

    def candidate_supports_vision(self, candidate: Candidate) -> bool:
        """这个候选既能传图，也被模型能力标记为视觉可用。

        供应商类型只说明「协议层能不能带图」；模型能力才是「这个模型看不看得见」。
        两者都满足才允许候选接带图请求——比如一个支持图片的 OpenAI 兼容上游，
        但模型能力里 `vision=false`，它仍应被跳过，而不是把图发过去。
        未配置能力时不猜，按不支持处理（与 `supports_vision` 的既有口径一致）。
        """
        if not candidate.spec.supports_vision:
            return False
        capability = self.capabilities_for(candidate.upstream_model, candidate.provider_id)
        return bool(capability and capability.vision and capability.chat_eligible)


# ----------------------------------------------------------------------
# 构造与校验
# ----------------------------------------------------------------------


def _spec_from_config(provider_id: str, config: ProviderConfig) -> ProviderSpec:
    return ProviderSpec(
        id=provider_id,
        kind=config.kind,
        base_url=config.base_url,
        api_key=config.api_key,
        timeout_seconds=(
            config.timeout_seconds if config.timeout_seconds is not None else settings.model_timeout_seconds
        ),
        default_model=config.model,
    )


def _legacy_spec() -> ProviderSpec:
    """根据单上游配置构建模型服务，拒绝未知类型。"""
    kind = settings.model_provider
    if kind == "ollama":
        return ProviderSpec(
            id=LEGACY_PROVIDER_ID,
            kind="ollama",
            base_url=settings.ollama_base_url,
            timeout_seconds=settings.model_timeout_seconds,
            default_model=settings.ollama_model,
            legacy=True,
        )
    if kind == "openai_compatible":
        return ProviderSpec(
            id=LEGACY_PROVIDER_ID,
            kind="openai_compatible",
            base_url=settings.model_base_url,
            api_key=settings.model_api_key,
            timeout_seconds=settings.model_timeout_seconds,
            legacy=True,
        )
    if kind != "mock":
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            "不支持的 MODEL_PROVIDER，请配置 openai_compatible 或 ollama",
            status_code=424,
        )
    return ProviderSpec(
        id=LEGACY_PROVIDER_ID,
        kind="mock",
        timeout_seconds=settings.model_timeout_seconds,
        legacy=True,
    )


def _routes_from_config(configs: list[RouteConfig], providers: dict[str, ProviderSpec]) -> tuple[ModelRoute, ...]:
    routes: list[ModelRoute] = []
    for item in configs:
        fallbacks = tuple(FallbackSpec(provider=fb.provider, model=fb.model) for fb in item.fallbacks)
        routes.append(
            ModelRoute(
                match=item.match,
                provider=item.provider,
                model=item.model,
                fallbacks=fallbacks,
            )
        )
    return tuple(routes)


def validate_routes(routes: tuple[ModelRoute, ...], providers: dict[str, ProviderSpec]) -> None:
    """启动期校验：路由引用的上游必须存在。

    **写错直接启动失败**——路由写错等到运行时才发现，症状是「某个模型
    莫名其妙 503」，排查成本远高于启动报错。
    """
    for route in routes:
        for provider_id in (route.provider, *(fb.provider for fb in route.fallbacks)):
            if provider_id not in providers:
                raise AppError(
                    ErrorCode.INTERNAL_ERROR,
                    f"路由规则引用了不存在的上游：{provider_id}",
                    status_code=500,
                    details={
                        "match": route.match,
                        "provider": provider_id,
                        "known_providers": sorted(providers),
                    },
                )


def validate_provider_kinds(providers: dict[str, ProviderSpec]) -> None:
    """启动期校验：上游类型必须有对应适配器。

    **未知 kind 直接启动失败**——静默落 Mock 的症状是「某个模型莫名其妙
    一句话都不说」，与「上游类型写错了」之间没有任何线索，排查成本远高于
    启动报错（与 `validate_routes` 同一个立场）。
    """
    unknown = {provider_id: spec.kind for provider_id, spec in providers.items() if not is_known_kind(spec.kind)}
    if not unknown:
        return
    raise AppError(
        ErrorCode.INTERNAL_ERROR,
        "配置里有不受支持的上游类型："
        + "、".join(f"{provider_id}={kind}" for provider_id, kind in sorted(unknown.items())),
        status_code=500,
        details={"unknown_kinds": unknown, "known_kinds": list(PROVIDER_KINDS)},
    )


def build_registry(
    provider_configs: dict[str, ProviderConfig] | None = None,
    route_configs: list[RouteConfig] | None = None,
) -> ProviderRegistry:
    """按配置构造注册表并校验。"""
    provider_configs = provider_configs if provider_configs is not None else settings.model_providers
    route_configs = route_configs if route_configs is not None else settings.model_routes

    if not provider_configs:
        # 兼容路径：旧配置合成单上游，行为与今天逐字节一致。
        providers = {LEGACY_PROVIDER_ID: _legacy_spec()}
        validate_provider_kinds(providers)
        routes: tuple[ModelRoute, ...] = (ModelRoute(match="*", provider=LEGACY_PROVIDER_ID),)
        return ProviderRegistry(providers, routes)

    providers = {
        provider_id: _spec_from_config(provider_id, config) for provider_id, config in provider_configs.items()
    }
    validate_provider_kinds(providers)
    routes = _routes_from_config(route_configs, providers)
    if not routes:
        # 没写路由规则 = 单上游兜底：落到清单里的第一个。
        first = next(iter(providers))
        routes = (ModelRoute(match="*", provider=first),)
    validate_routes(routes, providers)
    return ProviderRegistry(providers, routes)


_registry: ProviderRegistry | None = None
_registry_signature: tuple[Any, ...] | None = None


def _settings_signature() -> tuple[Any, ...]:
    """配置的指纹。变了就重建注册表（测试会改配置）。"""
    providers = tuple(
        sorted(
            (
                provider_id,
                config.kind,
                config.base_url,
                config.api_key,
                config.timeout_seconds,
                config.model,
            )
            for provider_id, config in settings.model_providers.items()
        )
    )
    routes = tuple(
        (
            item.match,
            item.provider,
            item.model,
            tuple((fb.provider, fb.model) for fb in item.fallbacks),
        )
        for item in settings.model_routes
    )
    legacy = (
        settings.model_provider,
        settings.model_base_url,
        settings.model_api_key,
        settings.ollama_base_url,
        settings.ollama_model,
        settings.model_timeout_seconds,
    )
    return (providers, routes, legacy)


def get_registry() -> ProviderRegistry:
    """进程级注册表。配置变了会自动重建。"""
    global _registry, _registry_signature
    local_rows = [row for row in records() if row["enabled"]]
    failover = configured_failover_policy()
    signature = (
        _settings_signature(),
        settings.local_model_catalog_path,
        tuple(tuple(row) for row in local_rows),
        tuple((rule.primary_model, tuple(rule.fallback_models)) for rule in failover.rules),
    )
    if _registry is None or _registry_signature != signature:
        configured = build_registry()
        specs = {spec.id: spec for spec in configured.provider_specs()}
        routes = list(configured.routes())
        local_models: list[tuple[str, str, str]] = []
        for row in local_rows:
            provider = public_record(row)
            provider_id = LOCAL_PREFIX + provider.id
            specs[provider_id] = ProviderSpec(
                id=provider_id,
                kind="openai_compatible",
                base_url=provider.base_url,
                api_key=provider_key(row),
                timeout_seconds=settings.model_timeout_seconds,
            )
            local_models.extend((model_alias(provider.id, model), provider_id, model) for model in provider.models)
        local_by_alias = {alias: (provider_id, model) for alias, provider_id, model in local_models}
        local_routes: list[ModelRoute] = []
        failover_by_primary = {rule.primary_model: rule.fallback_models for rule in failover.rules}
        for alias, provider_id, model in local_models:
            fallbacks: tuple[FallbackSpec, ...] = ()
            if alias in failover_by_primary:
                fallbacks = tuple(
                    FallbackSpec(provider=target[0], model=target[1])
                    for fallback in failover_by_primary[alias]
                    if (target := local_by_alias.get(fallback)) is not None
                )
            local_routes.append(ModelRoute(match=alias, provider=provider_id, model=model, fallbacks=fallbacks))
        routes[:0] = local_routes
        _registry = ProviderRegistry(specs, tuple(routes))
        _registry_signature = signature
    return _registry


def reset_registry() -> None:
    """测试用：丢掉缓存的注册表，下次访问按当前配置重建。"""
    global _registry, _registry_signature
    _registry = None
    _registry_signature = None
