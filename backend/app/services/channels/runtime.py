"""宿主侧接线：把「渠道记录 + 解密后的配置」变成网关实例。

这里是**唯一**知道 `prism_gateway` 与 `AppError` 如何互译的地方：

- 包抛 `GatewayError`（带状态码），宿主翻成 `AppError`；
- 包抛 `DeliveryError`，宿主翻成 `channel_delivery_failed`（502）；
- `BusyError` 由调用方翻成 503 + `Retry-After`。

放在一处的好处是：包的契约变了，只需要改这个文件，而不是改八个调用点。
"""

from __future__ import annotations

from prism_gateway import (
    BaseChannel,
    ChannelManager,
    DeliveryError,
    GatewayError,
    build,
    get_channel_class,
    transports,
)

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.entities import Channel
from app.services.channels import config as config_service

_STATUS_TO_CODE = {
    400: ErrorCode.VALIDATION_ERROR,
    401: ErrorCode.UNAUTHORIZED,
    403: ErrorCode.FORBIDDEN,
    422: ErrorCode.VALIDATION_ERROR,
}

_manager: ChannelManager | None = None


def get_manager() -> ChannelManager:
    """进程内单例：渠道实例按 id 挂在这里，出站时反查能力声明。"""
    global _manager
    if _manager is None:
        transports.configure(timeout_seconds=settings.channel_http_timeout_seconds)
        _manager = ChannelManager(
            timeout_seconds=settings.channel_gateway_timeout_seconds,
            max_inflight=settings.channel_gateway_max_inflight,
        )
    return _manager


def reset_manager() -> None:
    """测试用：丢掉单例，避免用例之间的在飞计数与实例缓存互相影响。"""
    global _manager
    _manager = None


def channel_from_row(row: Channel) -> BaseChannel:
    """构造实例；凭据在内存里解密，不落任何日志。"""
    channel_class = get_channel_class(row.kind)
    config = config_service.decrypt(
        row.tenant_id,
        row.id,
        row.config_json,
        secret_fields=channel_class.secret_fields,
    )
    return build(row.kind, config, channel_id=row.id, label=row.name)


def attached_channel(row: Channel) -> BaseChannel:
    """构造并挂到 manager 上（入站与主动推送都要走这一步）。"""
    channel = channel_from_row(row)
    get_manager().attach(channel)
    return channel


def to_app_error(exc: GatewayError) -> AppError:
    return AppError(
        _STATUS_TO_CODE.get(exc.status_code, ErrorCode.VALIDATION_ERROR),
        exc.message,
        status_code=exc.status_code,
        details=exc.details,
        headers=exc.headers,
    )


def delivery_error(exc: DeliveryError) -> AppError:
    return AppError(ErrorCode.CHANNEL_DELIVERY_FAILED, str(exc)[:300], status_code=502)
