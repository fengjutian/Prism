"""Connection settings shared by OpenAI-compatible requests.

**为什么连接信息要能按上游传进来**：网关支持多上游之后，
"用哪个 base_url / 哪个 key / 多久超时" 就不再是全局唯一的一份了。
所以这里既保留旧的 `openai_connection()`（读全局配置，兼容既有调用），
也提供按 binding 构造的版本。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

# 鉴权方式。写死 Bearer 的话 Anthropic 直接 401：
# 它要的是 `x-api-key` + `anthropic-version`，不是 `Authorization: Bearer`。
AUTH_STYLE_BEARER = "bearer"
AUTH_STYLE_X_API_KEY = "x-api-key"
AUTH_STYLE_NONE = "none"
AUTH_STYLES = (AUTH_STYLE_BEARER, AUTH_STYLE_X_API_KEY, AUTH_STYLE_NONE)

# Anthropic 的 API 版本头：不带就是 400。
ANTHROPIC_VERSION = "2023-06-01"


@dataclass(frozen=True)
class ModelConnection:
    base_url: str
    api_key: str = field(repr=False)
    timeout: float
    # 鉴权方式：bearer / x-api-key / none。默认 bearer —— 今天的行为逐字节不变。
    auth_style: str = AUTH_STYLE_BEARER
    # 额外请求头。成对存放（frozen dataclass 要能哈希）。
    extra_headers: tuple[tuple[str, str], ...] = ()

    def url(self, path: str) -> str:
        return f"{self.base_url.rstrip('/')}/{path}"

    @property
    def headers(self) -> dict[str, str]:
        """按鉴权方式生成请求头。

        **未知方式直接报错**：静默落回 Bearer 会把「配错了」变成「401」，
        排查成本高得多。
        """
        if self.auth_style == AUTH_STYLE_BEARER:
            headers = {"Authorization": f"Bearer {self.api_key}"}
        elif self.auth_style == AUTH_STYLE_X_API_KEY:
            headers = {"x-api-key": self.api_key, "anthropic-version": ANTHROPIC_VERSION}
        elif self.auth_style == AUTH_STYLE_NONE:
            headers = {}
        else:
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                f"未知的模型鉴权方式：{self.auth_style}",
                status_code=500,
            )
        headers.update(dict(self.extra_headers))
        return headers


def openai_connection(
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout: float | None = None,
) -> ModelConnection:
    """构造 OpenAI 兼容连接。

    不传参数时读全局配置（今天的唯一用法）；网关按上游构造时会显式传值。
    """
    resolved_base_url = base_url if base_url is not None else settings.model_base_url
    resolved_key = api_key if api_key is not None else settings.model_api_key
    resolved_timeout = timeout if timeout is not None else settings.model_timeout_seconds

    if not resolved_key:
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            "模型未配置：请设置 MODEL_API_KEY，或将 MODEL_PROVIDER 切回 mock",
            status_code=424,
        )
    return ModelConnection(resolved_base_url, resolved_key, resolved_timeout)


def require_vision_model(model: str, provider_id: str | None = None) -> None:
    """这个模型能不能吃图片。

    `provider_id` 给了就按该上游判断（网关知道路由结果）；
    没给就沿用全局判断（今天的行为）。

    **兼容路径要特别小心**：`provider_id` 指向的是「用旧配置合成」的上游时，
    仍然按全局配置判断——那条路径的行为必须与今天逐字节一致
    （测试会改 `settings.model_provider` 与能力标记）。
    """
    supported: bool
    if provider_id:
        from app.services.model_providers.registry import get_registry

        registry = get_registry()
        spec = registry.provider_spec(provider_id)
        if spec is not None and not spec.legacy:
            supported = registry.supports_vision(model, provider_id)
        else:
            supported = settings.supports_image_input(model)
    else:
        supported = settings.supports_image_input(model)
    if not supported:
        raise AppError(ErrorCode.VALIDATION_ERROR, "当前模型未启用图片输入", status_code=422)


def require_vision_route(model: str) -> None:
    """这条路由的候选链里是否至少有一个能接图片的上游。

    与 `require_vision_model` 的区别：这里问的是**整条路由**而不是当前主上游。
    主模型看不了图、但 fallback 能看时，请求应当放行到网关，由网关挑出
    符合条件的候选；否则网关的候选过滤永远没有机会生效。
    """
    from app.services.model_providers.registry import get_registry

    try:
        registry = get_registry()
        candidates = registry.candidates(model)
    except Exception:
        candidates = ()
    supported = (
        any(registry.candidate_supports_vision(candidate) for candidate in candidates)
        if candidates
        else settings.supports_image_input(model)
    )
    if not supported:
        raise AppError(ErrorCode.VALIDATION_ERROR, "当前模型未启用图片输入", status_code=422)
