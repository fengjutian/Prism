"""本地 ONNX 语义模型的嵌入后端。

**默认不启用。** 默认后端是 `local-hash`（`embeddings.py`），本模块只被
`embeddings.get_embedding_provider()` 在 `KNOWLEDGE_EMBEDDING_BACKEND=onnx`
时**懒加载**——默认路径既不 import `onnxruntime`，也不 import `tokenizers`。

三件事必须同时具备，缺一不可：

1. **推理运行时 `onnxruntime`**：已经在 `backend/requirements.txt` 里
   （rapidocr 的依赖），**不需要新增**；
2. **tokenizer `tokenizers`**（HF 的 Rust 实现，纯 wheel、无需编译）：
   **可选依赖**，清单在 `backend/requirements-onnx.txt`；没装时 ONNX 后端不可用，
   但默认的 local-hash 路径**完全不受影响**；
3. **模型文件**（`.onnx` + `tokenizer.json`）：**不进仓库**。各模型许可证不同
   （部分有商用限制），必须由部署方逐个确认后自己放置。

## 推理跑在哪（口径）

onnxruntime 的会话 **CPU 密集且不可重入**。这里的处理是：

* 会话只在一个**专属的单线程 executor**（`max_workers=1`）里被调用，
  「不可重入」这条约束由线程模型保证：同一个会话永远不会被两个线程同时碰；
* `embed()` 是**同步**方法（`EmbeddingProvider` 协议就是同步的），
  调用它的那条线程会被阻塞到推理结束；**等待有超时上限**
  （`KNOWLEDGE_ONNX_TIMEOUT_SECONDS`），超时抛错而不是无限等；
* 单次 ORT 推理的**批大小有上限**（`KNOWLEDGE_ONNX_MAX_BATCH`），
  超过就自动切批，每批各自计时。

**会不会阻塞 asyncio 事件循环**：本仓会触发 embedding 的 HTTP 入口都是
**同步路由**（`knowledge_routes.py` 的 `def search` / `def upload_document`），
Starlette 把同步路由放到线程池里跑 → **HTTP 请求不会占住事件循环**。
但后台异步任务里有两处是 async 函数里的**同步调用**：
`index_worker.py` 里的 `replace_document_chunks(...)`、
`agent_harness.py` 里的语义缓存读写——ONNX 后端下它们会占住事件循环。
这两处属于「推理层」批次，见 `docs/features/models/onnx-embedding-backend.md`。
"""

from __future__ import annotations

import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from functools import partial
from importlib import import_module
from pathlib import Path
from typing import Any

from app.core.errors import AppError, ErrorCode
from app.services.knowledge_base.embeddings import normalize

_load_onnxruntime = partial(import_module, "onnxruntime")
_load_tokenizers = partial(import_module, "tokenizers")
_load_numpy = partial(import_module, "numpy")


logger = logging.getLogger(__name__)

BACKEND_NAME = "onnx"

# 单次 ORT 推理的批大小上限 / 每批的等待上限（秒）。
DEFAULT_MAX_BATCH = 16
DEFAULT_TIMEOUT_SECONDS = 10.0
# 单条文本的 token 上限：超了截断，否则一段长文能把推理拖到分钟级。
DEFAULT_MAX_LENGTH = 512

# knowledge_bases.embedding_model 是 String(60)，provider 名字必须放得下。
NAME_MAX_LENGTH = 60


# ---------------------------------------------------------------------------
# 加载：模型与 tokenizer
# ---------------------------------------------------------------------------


def _load_session(model_path: str) -> Any:
    """加载 onnxruntime 会话。

    **先查文件再查依赖**：文件没配是最常见的错，提示要直接指向它。
    """
    if not model_path:
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            "ONNX 嵌入后端没有配置模型文件（KNOWLEDGE_ONNX_MODEL_PATH）",
            status_code=424,
        )
    path = Path(model_path)
    if not path.is_file():
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            f"ONNX 模型文件不存在：{model_path}",
            status_code=424,
        )
    try:
        onnxruntime = _load_onnxruntime()
    except ImportError as exc:
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            "ONNX 嵌入后端缺少可选依赖 onnxruntime",
            status_code=424,
        ) from exc
    try:
        options = onnxruntime.SessionOptions()
        # 3 = ERROR：onnxruntime 默认会把算子日志打到 stderr，吵。
        options.log_severity_level = 3
        return onnxruntime.InferenceSession(
            str(path),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
    except Exception as exc:
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            f"ONNX 模型加载失败：{model_path}",
            status_code=424,
        ) from exc


def _load_tokenizer(tokenizer_path: str) -> Any:
    """加载 HF tokenizers 格式的 tokenizer（tokenizer.json）。"""
    if not tokenizer_path:
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            "ONNX 嵌入后端没有配置 tokenizer（KNOWLEDGE_ONNX_TOKENIZER_PATH）",
            status_code=424,
        )
    path = Path(tokenizer_path)
    if not path.is_file():
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            f"ONNX tokenizer 文件不存在：{tokenizer_path}",
            status_code=424,
        )
    try:
        Tokenizer = _load_tokenizers().Tokenizer
    except ImportError as exc:
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            "ONNX 嵌入后端缺少可选依赖 tokenizers（装 backend/requirements-onnx.txt）",
            status_code=424,
        ) from exc
    try:
        return Tokenizer.from_file(str(path))
    except Exception as exc:
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            f"ONNX tokenizer 加载失败：{tokenizer_path}",
            status_code=424,
        ) from exc


def _session_shape(session: Any) -> tuple[int, bool]:
    """返回 (向量维度, 输出是否已经池化)。

    3 维输出 `[batch, seq, dim]` 要按 attention_mask 做均值池化；
    2 维输出 `[batch, dim]` 说明模型内部已经池化好了。
    """
    outputs = session.get_outputs()
    if not outputs:
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            "ONNX 模型没有输出，无法推断向量维度",
            status_code=424,
        )
    shape = list(outputs[0].shape)
    if len(shape) not in (2, 3):
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            f"ONNX 模型输出形状不受支持：{shape}",
            status_code=424,
        )
    dimension = shape[-1]
    if not isinstance(dimension, int) or dimension <= 0:
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            f"ONNX 模型的向量维度不是常量：{shape}",
            status_code=424,
        )
    return dimension, len(shape) == 2


def _model_id(model_path: str) -> str:
    """从模型文件名取一个短标识（会进 provider 名字与知识库记录）。"""
    stem = Path(model_path).stem or "model"
    return re.sub(r"[^0-9A-Za-z._-]+", "-", stem).strip("-") or "model"


def _provider_name(model_id: str, dimension: int) -> str:
    """`onnx:<模型标识>:<维度>`。

    带上维度是为了「同一个模型名、换了份权重」这种情况也能被认出来——
    维度不同就不能混着检索。
    """
    prefix = f"{BACKEND_NAME}:"
    suffix = f":{dimension}"
    budget = NAME_MAX_LENGTH - len(prefix) - len(suffix)
    return f"{prefix}{model_id[:budget]}{suffix}"


def _as_array(values: list[list[int]]) -> Any:
    """喂给 onnxruntime 的是 numpy 数组。

    numpy 是 onnxruntime 的依赖，正常路径一定有；测试里用假会话时
    没有 numpy，普通 list 也够用。
    """
    try:
        np = _load_numpy()
    except ImportError:
        return values
    return np.asarray(values, dtype=np.int64)


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------


class OnnxEmbedding:
    """用本地 ONNX 语义模型算向量。

    **同步**实现：与 `EmbeddingProvider` 协议一致（上层本来就是同步调用）。
    推理在专属的单线程 executor 里跑（会话不可重入），等待有超时上限。
    """

    def __init__(
        self,
        *,
        model_path: str,
        tokenizer_path: str,
        max_batch: int = DEFAULT_MAX_BATCH,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_length: int = DEFAULT_MAX_LENGTH,
        session: Any | None = None,
        tokenizer: Any | None = None,
    ) -> None:
        self._model_path = model_path
        self._tokenizer_path = tokenizer_path
        self._max_batch = max(1, int(max_batch))
        self._timeout_seconds = max(0.1, float(timeout_seconds))
        self._max_length = max(1, int(max_length))
        # session / tokenizer 可以直接注入：测试用假实现，不碰真模型文件。
        self._session = session if session is not None else _load_session(model_path)
        self._tokenizer = tokenizer if tokenizer is not None else _load_tokenizer(tokenizer_path)
        self._dimension, self._pooled = _session_shape(self._session)
        self.dimension: int = self._dimension
        self.name: str = _provider_name(_model_id(model_path), self._dimension)
        self._executor: ThreadPoolExecutor | None = None
        self._executor_lock = threading.Lock()

    # -- EmbeddingProvider ------------------------------------------------

    def embed(self, texts: list[str]) -> list[list[float]]:
        items = list(texts)
        if not items:
            return []
        vectors: list[list[float]] = []
        # 批大小有上限：一次塞太多会让单次推理时间失控。
        for start in range(0, len(items), self._max_batch):
            vectors.extend(self._embed_batch(items[start : start + self._max_batch]))
        return vectors

    # -- 内部 -------------------------------------------------------------

    def _embed_batch(self, batch: list[str]) -> list[list[float]]:
        ids_rows, mask_rows = self._encode(batch)
        width = max((len(ids) for ids in ids_rows), default=0)
        if width == 0:
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                "ONNX tokenizer 没有产出任何 token",
                status_code=500,
            )
        input_ids = [ids + [0] * (width - len(ids)) for ids in ids_rows]
        attention_mask = [mask + [0] * (width - len(mask)) for mask in mask_rows]
        feed = self._build_feed(input_ids, attention_mask)
        outputs = self._run(feed)
        return self._to_vectors(outputs, attention_mask)

    def _encode(self, batch: list[str]) -> tuple[list[list[int]], list[list[int]]]:
        encodings = self._tokenizer.encode_batch(list(batch))
        ids_rows: list[list[int]] = []
        mask_rows: list[list[int]] = []
        for encoding in encodings:
            ids = [int(value) for value in encoding.ids][: self._max_length]
            mask = [int(value) for value in encoding.attention_mask][: self._max_length]
            if len(mask) < len(ids):
                mask = mask + [0] * (len(ids) - len(mask))
            ids_rows.append(ids)
            mask_rows.append(mask)
        return ids_rows, mask_rows

    def _build_feed(
        self,
        input_ids: list[list[int]],
        attention_mask: list[list[int]],
    ) -> dict[str, Any]:
        """按模型声明的输入名组装 feed。

        模型要的输入名认不出来就报错——宁可失败，也不要塞一份错的输入
        让它算出一个看着正常、其实没意义的向量。
        """
        feed: dict[str, Any] = {}
        for spec in self._session.get_inputs():
            name = spec.name
            lowered = name.lower()
            if "attention_mask" in lowered:
                feed[name] = _as_array(attention_mask)
            elif "token_type_ids" in lowered:
                feed[name] = _as_array([[0] * len(row) for row in input_ids])
            elif "input_ids" in lowered or lowered in {"ids", "input"}:
                feed[name] = _as_array(input_ids)
            else:
                raise AppError(
                    ErrorCode.MODEL_NOT_CONFIGURED,
                    f"ONNX 模型需要本后端不认识的输入：{name}",
                    status_code=424,
                )
        if not feed:
            raise AppError(
                ErrorCode.MODEL_NOT_CONFIGURED,
                "ONNX 模型没有可识别的输入",
                status_code=424,
            )
        return feed

    def _run(self, feed: dict[str, Any]) -> list[Any]:
        """在专属线程里跑推理。

        **会话只在这个线程里被碰**：onnxruntime 的会话不可重入，
        用单线程 executor 串行化，比在调用方线程里直接跑更安全。
        """
        executor = self._ensure_executor()
        future = executor.submit(self._session.run, None, feed)
        try:
            return future.result(timeout=self._timeout_seconds)
        except FutureTimeout as exc:
            # 跑着的那个任务没法从 Python 侧掐断，但**结果不采用**——
            # 超时的向量比没有向量更危险。
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                f"ONNX 推理超时（超过 {self._timeout_seconds:.0f} 秒）",
                status_code=500,
            ) from exc
        except AppError:
            raise
        except Exception as exc:
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                f"ONNX 推理失败：{exc}",
                status_code=500,
            ) from exc

    def _ensure_executor(self) -> ThreadPoolExecutor:
        with self._executor_lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=1,
                    thread_name_prefix="onnx-embedding",
                )
            return self._executor

    def _to_vectors(
        self,
        outputs: list[Any],
        attention_mask: list[list[int]],
    ) -> list[list[float]]:
        if not outputs:
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                "ONNX 推理没有返回任何输出",
                status_code=500,
            )
        hidden = outputs[0]
        vectors: list[list[float]] = []
        if self._pooled:
            # [batch, dim]：模型内部已经池化过了。
            for row in hidden:
                vectors.append(normalize([float(value) for value in row]))
            return vectors
        # [batch, seq, dim]：按 attention_mask 做均值池化（padding 不算数）。
        for index, row in enumerate(hidden):
            weights = attention_mask[index] if index < len(attention_mask) else []
            pooled = [0.0] * len(row[0]) if len(row) else []
            used = 0.0
            for position, token_vector in enumerate(row):
                weight = weights[position] if position < len(weights) else 1
                if weight <= 0:
                    continue
                used += weight
                for axis, value in enumerate(token_vector):
                    pooled[axis] += float(value) * weight
            if used > 0:
                pooled = [value / used for value in pooled]
            vectors.append(normalize(pooled))
        return vectors


# ---------------------------------------------------------------------------
# 工厂
# ---------------------------------------------------------------------------

_provider_cache: dict[tuple[str, str, int, float], OnnxEmbedding] = {}
_provider_lock = threading.Lock()


def build_onnx_provider(
    *,
    model_path: str,
    tokenizer_path: str,
    max_batch: int = DEFAULT_MAX_BATCH,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    session: Any | None = None,
    tokenizer: Any | None = None,
) -> OnnxEmbedding:
    """拿到（并缓存）ONNX provider。

    **必须缓存**：onnxruntime 的会话加载一次要几百毫秒到几秒，
    每次调用都新建会话等于每次请求都重新加载一遍模型。

    `session` / `tokenizer` 可以直接注入：测试用假实现，不碰真模型文件。
    """
    key = (model_path, tokenizer_path, int(max_batch), float(timeout_seconds))
    with _provider_lock:
        provider = _provider_cache.get(key)
        if provider is None:
            provider = OnnxEmbedding(
                model_path=model_path,
                tokenizer_path=tokenizer_path,
                max_batch=max_batch,
                timeout_seconds=timeout_seconds,
                session=session,
                tokenizer=tokenizer,
            )
            _provider_cache[key] = provider
        return provider


def reset_provider_cache() -> None:
    """清掉缓存的 provider（测试用；换模型文件后要重新加载）。"""
    with _provider_lock:
        _provider_cache.clear()
