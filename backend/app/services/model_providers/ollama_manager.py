"""Ollama 本地模型的下载与目录管理（协议层）。

Ollama 的管理面只有三个 HTTP 端点，本模块把它们封成一层薄客户端：

| 端点 | 用途 | 返回形态 |
|---|---|---|
| `GET /api/tags` | 已装模型列表（目录管理） | JSON |
| `POST /api/pull` | 拉取模型 | **NDJSON 流**（逐帧进度） |
| `DELETE /api/delete` | 删除已装模型 | JSON |

**为什么不引入 `ollama` Python SDK。** SDK 不可 mock：一旦用它，
测试就必须真的装一个 Ollama 才跑得动。本仓 provider 层一律是
httpx + `httpx.MockTransport` 打桩（见 `ollama_provider.py`），
这里保持同一套：传输层可注入，测试不碰真实服务。

**这里只做协议层**：不碰数据库、不起后台任务。落库与轮询在
`services/model_providers/download_jobs.py`。

**错误一律映射成 `AppError`**（`MODEL_PROVIDER_ERROR`，502）：上游挂了
不是本仓的 bug，但客户端需要一个能分支的错误码，不能拿到裸的
`httpx` 异常。
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import httpx

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

# Ollama 的模型引用形如 `qwen2.5:7b` / `llama3` / `library/llama3`。
# 只放行这些字符：模型名会进到 HTTP 请求体与查询参数里，
# 顺手挡掉空格、控制字符与路径分隔符（`..` 单独再挡一次）。
_MODEL_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$")

# 老版本 Ollama 只在 status 文本里给百分比（"pulling 42%"）。
_PERCENT_IN_STATUS = re.compile(r"(\d{1,3})\s*%")

# 拉模型时的读超时。拉一个 7B 模型要几分钟，连接建立得快但**中间可能长时间没数据**，
# 所以读超时给得比普通模型调用（`settings.model_timeout_seconds`）宽得多；
# 连不上仍然是快速失败（connect 超时 10 秒）。
PULL_READ_TIMEOUT_SECONDS = 900.0

_ERROR_BODY_LIMIT = 500


@dataclass(frozen=True)
class InstalledModel:
    """已装模型的一条记录（`GET /api/tags` 的一项）。"""

    name: str
    size_bytes: int = 0
    digest: str = ""
    modified_at: str = ""
    family: str = ""
    parameter_size: str = ""
    quantization_level: str = ""
    model_format: str = ""


@dataclass(frozen=True)
class PullProgress:
    """拉取进度的一帧（`POST /api/pull` 的 NDJSON 一行）。"""

    status: str
    percent: int = 0
    completed: int = 0
    total: int = 0
    digest: str = ""


ProgressCallback = Callable[[PullProgress], None]


def validate_model_name(name: str) -> str:
    """校验并归一一个 Ollama 模型引用。

    模型名会进到请求体与查询参数里，所以当成**不可信输入**处理：
    只接受「字母数字开头 + 字母数字与 `._:/-`」，且不许出现 `..`。
    """
    value = (name or "").strip()
    if not value:
        raise ValueError("模型名不能为空")
    if len(value) > 200:
        raise ValueError("模型名过长（最长 200 字符）")
    if ".." in value:
        raise ValueError("模型名不合法")
    if not _MODEL_NAME_PATTERN.match(value):
        raise ValueError("模型名不合法（只允许字母、数字与 . _ : / -）")
    return value


def _as_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return 0


def _percent_of(chunk: dict[str, Any]) -> int:
    """从一帧进度里算出百分比（0..100）。

    优先用 `completed / total`；没有 total 时退回 status 文本里的百分数
    （老版本 Ollama 的写法）。都没有就是 0——**不猜**。
    """
    total = _as_int(chunk.get("total"))
    completed = _as_int(chunk.get("completed"))
    if total > 0:
        return max(0, min(100, completed * 100 // total))
    match = _PERCENT_IN_STATUS.search(str(chunk.get("status") or ""))
    if match:
        return max(0, min(100, int(match.group(1))))
    return 0


def _parse_tags(payload: Any) -> list[InstalledModel]:
    """解析 `GET /api/tags` 的响应。字段缺失就少给，不报错。"""
    if not isinstance(payload, dict):
        return []
    raw_models = payload.get("models")
    if not isinstance(raw_models, list):
        return []

    models: list[InstalledModel] = []
    for item in raw_models:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("model") or "").strip()
        if not name:
            continue
        raw_details = item.get("details")
        details = raw_details if isinstance(raw_details, dict) else {}
        models.append(
            InstalledModel(
                name=name,
                size_bytes=_as_int(item.get("size")),
                digest=str(item.get("digest") or ""),
                modified_at=str(item.get("modified_at") or ""),
                family=str(details.get("family") or ""),
                parameter_size=str(details.get("parameter_size") or ""),
                quantization_level=str(details.get("quantization_level") or ""),
                model_format=str(details.get("format") or ""),
            )
        )
    return models


class OllamaManager:
    """Ollama 管理面客户端。

    传输层可注入（测试用 `httpx.MockTransport`），地址可注入
    （默认读 `settings.ollama_base_url`）。
    """

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        base_url: str | None = None,
        timeout: float | None = None,
    ) -> None:
        self._transport = transport
        self._base_url = base_url
        self._timeout = timeout

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    def _resolve_base_url(self) -> str:
        base_url = (self._base_url or settings.ollama_base_url).rstrip("/")
        if not base_url:
            raise AppError(
                ErrorCode.MODEL_NOT_CONFIGURED,
                "Ollama 未配置：请设置 OLLAMA_BASE_URL",
                status_code=424,
            )
        return base_url

    def _client_timeout(self) -> httpx.Timeout:
        return httpx.Timeout(
            self._timeout if self._timeout is not None else settings.model_timeout_seconds,
            connect=10.0,
        )

    def _pull_timeout(self) -> httpx.Timeout:
        return httpx.Timeout(
            PULL_READ_TIMEOUT_SECONDS,
            connect=10.0,
            write=30.0,
            pool=10.0,
        )

    @staticmethod
    def _raise_for_status(response: httpx.Response, body: str) -> None:
        raise AppError(
            ErrorCode.MODEL_PROVIDER_ERROR,
            f"Ollama 返回 {response.status_code}：{body}",
            status_code=502,
            # provider_status 原样透出，网关据此判断能不能重试。
            details={"provider_status": response.status_code},
        )

    @staticmethod
    def _raise_unreachable(base_url: str, exc: Exception) -> AppError:
        return AppError(
            ErrorCode.MODEL_PROVIDER_ERROR,
            f"无法连接 Ollama（{base_url}）：{exc.__class__.__name__}",
            status_code=502,
        )

    # ------------------------------------------------------------------
    # 三个协议
    # ------------------------------------------------------------------

    async def list_models(self) -> list[InstalledModel]:
        """`GET /api/tags`：已装模型列表。"""
        base_url = self._resolve_base_url()
        async with httpx.AsyncClient(
            transport=self._transport, timeout=self._client_timeout()
        ) as client:
            try:
                response = await client.get(f"{base_url}/api/tags")
            except httpx.HTTPError as exc:
                raise self._raise_unreachable(base_url, exc) from exc

            if response.status_code >= 400:
                body = response.text[:_ERROR_BODY_LIMIT]
                self._raise_for_status(response, body)
            try:
                payload = response.json()
            except ValueError as exc:
                raise AppError(
                    ErrorCode.MODEL_PROVIDER_ERROR,
                    "Ollama 返回的不是 JSON（/api/tags）",
                    status_code=502,
                ) from exc
            return _parse_tags(payload)

    async def iter_pull_progress(self, model: str) -> AsyncIterator[PullProgress]:
        """`POST /api/pull`：流式 NDJSON 进度。

        逐帧产出进度。**流里出现 `{"error": ...}` 就抛错**——Ollama 对
        「模型不存在」这类失败是 HTTP 200 + 流里一个 error 帧，
        不看内容就会把失败当成成功。
        """
        base_url = self._resolve_base_url()
        name = validate_model_name(model)

        async with httpx.AsyncClient(
            transport=self._transport, timeout=self._pull_timeout()
        ) as client:
            saw_success = False
            try:
                async with client.stream(
                    "POST", f"{base_url}/api/pull", json={"model": name, "stream": True}
                ) as response:
                    if response.status_code >= 400:
                        body = (await response.aread()).decode("utf-8", "replace")
                        self._raise_for_status(response, body[:_ERROR_BODY_LIMIT])

                    async for line in response.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            chunk = json.loads(line)
                        except json.JSONDecodeError:
                            # 流里混入非 JSON 行（例如服务端日志）时跳过，不整条失败
                            continue
                        if not isinstance(chunk, dict):
                            continue

                        error = chunk.get("error")
                        if error:
                            raise AppError(
                                ErrorCode.MODEL_PROVIDER_ERROR,
                                f"Ollama 拉取失败：{str(error)[:300]}",
                                status_code=502,
                            )

                        status = str(chunk.get("status") or "")
                        yield PullProgress(
                            status=status,
                            percent=_percent_of(chunk),
                            completed=_as_int(chunk.get("completed")),
                            total=_as_int(chunk.get("total")),
                            digest=str(chunk.get("digest") or ""),
                        )
                        if status == "success":
                            saw_success = True
                            break
            except httpx.HTTPError as exc:
                raise self._raise_unreachable(base_url, exc) from exc

            if not saw_success:
                # 流结束了但没有 success 帧：下载没跑完（连接断了 / 上游截断）。
                raise AppError(
                    ErrorCode.MODEL_PROVIDER_ERROR,
                    "Ollama 拉取流意外结束（没有收到 success）",
                    status_code=502,
                )

    async def pull(self, model: str, *, on_progress: ProgressCallback | None = None) -> None:
        """拉模型；每收到一帧进度调一次 `on_progress`。

        这是**同步等它跑完**的那一层——只给后台 worker 用；
        HTTP 请求绝不能走这里（拉模型可能跑几分钟）。
        """
        async for progress in self.iter_pull_progress(model):
            if on_progress is not None:
                on_progress(progress)

    async def delete_model(self, model: str) -> None:
        """`DELETE /api/delete`：删掉一个已装模型。"""
        base_url = self._resolve_base_url()
        name = validate_model_name(model)

        async with httpx.AsyncClient(
            transport=self._transport, timeout=self._client_timeout()
        ) as client:
            try:
                response = await client.request(
                    "DELETE", f"{base_url}/api/delete", json={"name": name}
                )
            except httpx.HTTPError as exc:
                raise self._raise_unreachable(base_url, exc) from exc

            if response.status_code >= 400:
                body = response.text[:_ERROR_BODY_LIMIT]
                self._raise_for_status(response, body)


# ---------------------------------------------------------------------------
# 模块级便捷函数（测试与单点调用用）
# ---------------------------------------------------------------------------


async def list_installed_models(
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    base_url: str | None = None,
    timeout: float | None = None,
) -> list[InstalledModel]:
    """已装模型列表（`GET /api/tags`）。"""
    manager = OllamaManager(transport=transport, base_url=base_url, timeout=timeout)
    return await manager.list_models()


async def pull_model(
    model: str,
    *,
    on_progress: ProgressCallback | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    base_url: str | None = None,
    timeout: float | None = None,
) -> None:
    """拉模型（`POST /api/pull`），逐帧回调进度。"""
    manager = OllamaManager(transport=transport, base_url=base_url, timeout=timeout)
    await manager.pull(model, on_progress=on_progress)


async def delete_model(
    model: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    base_url: str | None = None,
    timeout: float | None = None,
) -> None:
    """删除已装模型（`DELETE /api/delete`）。"""
    manager = OllamaManager(transport=transport, base_url=base_url, timeout=timeout)
    await manager.delete_model(model)
