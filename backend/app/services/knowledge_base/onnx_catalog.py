"""ONNX 模型目录：把「模型文件放在哪、叫什么、能不能用」变成可枚举的东西。

## 只做目录，不做下载

模型从哪来、许可证怎么确认，是部署方的事（见
[onnx-embedding-backend.md](docs/features/models/onnx-embedding-backend.md) §5「明确不做」）。
仓库里不放 `.onnx`，平台也不替用户从网上下载——那既躲不开许可证问题，也会把
「任意 URL 下载」变成一个新的 SSRF 面。这里解决的是它下游的问题：

- 模型散落在某个目录里时，运维**看不见**自己装了什么；
- 切模型要改环境变量、重启，而且**没有任何前置校验**——配错了要等第一次检索
  才发现（`MODEL_NOT_CONFIGURED`）；
- 删模型没有入口，只能上机器 `rm -rf`，很容易顺手删掉正在用的那份。

## 目录约定

```text
<KNOWLEDGE_ONNX_MODELS_DIR>/
  bge-small-zh/
    model.onnx
    tokenizer.json
  e5-large/
    model.onnx
    tokenizer.json
```

**一个子目录 = 一个模型，目录名就是模型名**（`KNOWLEDGE_ONNX_MODEL_NAME` 选它）。
两个文件缺一不可：只认文件名是刻意的——让「这个目录能不能用」有一眼可判的答案，
而不是靠猜哪个 `.onnx` 是主文件。

## 与显式路径的关系

`KNOWLEDGE_ONNX_MODEL_PATH` / `KNOWLEDGE_ONNX_TOKENIZER_PATH` 仍然有效（老部署零改动）。
**配了名字就以名字为准**：名字走目录解析，顺带做「文件在不在、是不是空文件」的校验；
两者都配的时候不报错，但名字优先——这是唯一让「界面选的模型」能压过旧环境变量的方式。
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

# 一个模型目录里必须有的两个文件。
ONNX_FILENAME = "model.onnx"
TOKENIZER_FILENAME = "tokenizer.json"

# 模型名会进路径与 provider 名字，规则收窄到「字母数字开头 + 常见符号」：
# 不允许 `.` 开头（不想要隐藏目录）、不允许 `/` 与 `\`（不想要路径穿越）。
_MODEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

# tokenizer.json 最小合法长度：`{}` 都有 2 字节，用它挡「0 字节占位文件」这种低级错误。
_MIN_TOKENIZER_BYTES = 16


@dataclass(frozen=True)
class OnnxModelInfo:
    """扫描出来的一个模型目录。`problems` 非空表示它**不能**被选中。"""

    name: str
    directory: Path
    model_path: Path
    tokenizer_path: Path
    size_bytes: int
    active: bool
    problems: tuple[str, ...] = ()

    @property
    def usable(self) -> bool:
        return not self.problems


def _setting(name: str, default: object) -> object:
    """读配置项，与 `embeddings._setting` 同一口径（`settings` 是租户感知代理）。"""
    value = getattr(settings, name, None)
    return default if value is None else value


def catalog_root() -> Path:
    """模型目录的根；不存在也返回路径（扫描时按空目录处理）。"""
    raw = str(_setting("knowledge_onnx_models_dir", ".local/onnx-models") or ".local/onnx-models")
    return Path(raw).expanduser()


def active_model_name() -> str:
    """当前选中的模型名；没配名字时返回空串。

    显式路径指向目录里的某个模型时也认（`.../bge-small-zh/model.onnx` →
    `bge-small-zh`），否则界面永远显示「没有选中」，与实际行为不符。
    """
    name = str(_setting("knowledge_onnx_model_name", "") or "").strip()
    if name:
        return name
    explicit = str(_setting("knowledge_onnx_model_path", "") or "").strip()
    if not explicit:
        return ""
    try:
        parent = Path(explicit).expanduser().resolve().parent
        root = catalog_root().expanduser().resolve()
        if parent.parent == root:
            return parent.name
    except OSError:  # pragma: no cover - 解析失败就当没选中
        return ""
    return ""


def validate_model_name(name: str) -> str:
    """校验模型名；不合法直接 422（别把它拼进路径再说）。"""
    candidate = (name or "").strip()
    if not _MODEL_NAME.match(candidate):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"非法的 ONNX 模型名：{name!r}（只允许字母数字开头，含字母数字、点、下划线、连字符）",
            status_code=422,
        )
    return candidate


def scan_models() -> list[OnnxModelInfo]:
    """列出目录下的全部模型（按名字排序）。目录不存在时返回空列表。"""
    root = catalog_root()
    if not root.is_dir():
        return []
    active = active_model_name()
    models: list[OnnxModelInfo] = []
    for entry in sorted(root.iterdir(), key=lambda item: item.name.lower()):
        # 只认目录；根目录下的零散文件不猜（见模块说明）。
        if not entry.is_dir():
            continue
        model_path = entry / ONNX_FILENAME
        tokenizer_path = entry / TOKENIZER_FILENAME
        problems = _problems_for(entry, model_path, tokenizer_path)
        models.append(
            OnnxModelInfo(
                name=entry.name,
                directory=entry,
                model_path=model_path,
                tokenizer_path=tokenizer_path,
                size_bytes=_size_of(model_path) + _size_of(tokenizer_path),
                active=bool(active and entry.name == active),
                problems=problems,
            )
        )
    return models


def resolve_model(name: str) -> tuple[str, str]:
    """把模型名解析成（模型文件, tokenizer 文件）两个绝对路径。

    这是 `get_embedding_provider()` 唯一该走的入口：它保证「名字对、目录在、
    两个文件都非空」，把错误提前到取 provider 的那一刻，而不是第一次检索。
    """
    candidate = validate_model_name(name)
    root = catalog_root()
    directory = root / candidate
    # 名字已经挡住 `..`，这里再做一次包含性复检——两层防线，防的是将来有人放宽正则。
    try:
        resolved = directory.resolve()
        root_resolved = root.resolve()
    except OSError as exc:  # pragma: no cover - 只有损坏的链接才会走到
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            f"ONNX 模型目录不可读：{directory}",
            status_code=424,
        ) from exc
    if not resolved.is_relative_to(root_resolved) or not directory.is_dir():
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            f"ONNX 模型不存在：{candidate}（目录：{root}）",
            status_code=424,
        )
    problems = _problems_for(directory, directory / ONNX_FILENAME, directory / TOKENIZER_FILENAME)
    if problems:
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            f"ONNX 模型 {candidate} 不可用：{'；'.join(problems)}",
            status_code=424,
        )
    return str(directory / ONNX_FILENAME), str(directory / TOKENIZER_FILENAME)


def delete_model(name: str) -> int:
    """删掉一个模型目录，返回释放的字节数。

    拒绝删除**当前选中**的模型：那会让下一次检索直接 424，而现场看到的表现是
    「知识库突然检索不了」。要删就先在运行时配置里切到别的模型。
    """
    candidate = validate_model_name(name)
    if candidate == active_model_name():
        raise AppError(
            ErrorCode.CONFLICT,
            f"不能删除正在使用的 ONNX 模型：{candidate}（先切换 KNOWLEDGE_ONNX_MODEL_NAME）",
            status_code=409,
        )
    root = catalog_root()
    directory = root / candidate
    try:
        resolved = directory.resolve()
    except OSError as exc:  # pragma: no cover
        raise AppError(ErrorCode.NOT_FOUND, f"ONNX 模型不存在：{candidate}", status_code=404) from exc
    if not directory.is_dir() or not resolved.is_relative_to(root.resolve()):
        raise AppError(ErrorCode.NOT_FOUND, f"ONNX 模型不存在：{candidate}", status_code=404)
    freed = _size_of(directory / ONNX_FILENAME) + _size_of(directory / TOKENIZER_FILENAME)
    shutil.rmtree(directory, ignore_errors=True)
    return freed


def _problems_for(directory: Path, model_path: Path, tokenizer_path: Path) -> tuple[str, ...]:
    """这个目录能不能用？不能用的原因逐条列出（给界面显示，不是抛错）。"""
    problems: list[str] = []
    if not _MODEL_NAME.match(directory.name):
        problems.append("目录名不是合法的模型名（字母数字开头，可含 . _ -）")
    if not model_path.is_file():
        problems.append(f"缺少 {ONNX_FILENAME}")
    elif _size_of(model_path) == 0:
        problems.append(f"{ONNX_FILENAME} 是空文件")
    if not tokenizer_path.is_file():
        problems.append(f"缺少 {TOKENIZER_FILENAME}")
    elif _size_of(tokenizer_path) < _MIN_TOKENIZER_BYTES:
        problems.append(f"{TOKENIZER_FILENAME} 太小，可能不是合法的 tokenizer")
    return tuple(problems)


def _size_of(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0
