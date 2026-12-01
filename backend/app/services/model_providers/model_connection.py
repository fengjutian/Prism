"""Connection settings shared by OpenAI-compatible requests."""

from dataclasses import dataclass, field

from app.core.config import settings
from app.core.errors import AppError, ErrorCode


@dataclass(frozen=True)
class ModelConnection:
    base_url: str
    api_key: str = field(repr=False)
    timeout: float

    def url(self, path: str) -> str:
        return f"{self.base_url.rstrip('/')}/{path}"

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"}


def openai_connection() -> ModelConnection:
    if not settings.model_api_key:
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            "模型未配置：请设置 MODEL_API_KEY，或将 MODEL_PROVIDER 切回 mock",
            status_code=424,
        )
    return ModelConnection(
        settings.model_base_url, settings.model_api_key, settings.model_timeout_seconds
    )


def require_vision_model(model: str) -> None:
    capability = settings.model_capabilities.get(model)
    if (
        settings.model_provider != "openai_compatible"
        or capability is None
        or not capability.vision
        or not capability.chat_eligible
    ):
        raise AppError(ErrorCode.VALIDATION_ERROR, "当前模型未启用图片输入", status_code=422)
