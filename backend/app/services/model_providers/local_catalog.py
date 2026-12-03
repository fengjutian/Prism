"""Machine-local configuration shared by the model directory and gateway."""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

LOCAL_PREFIX = "local:"
DEFAULT_MODEL_KEY = "default_model"
# 与 Agent.model 的列宽一致：写进来的默认模型必须能落到这一列。
MAX_MODEL_CHARS = 120


class ProviderInput(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    name: str = Field(min_length=1, max_length=80)
    base_url: str = Field(min_length=1, max_length=512)
    api_key: SecretStr | None = None
    enabled: bool = False
    models: list[str] = Field(default_factory=list, max_length=200)


class ProviderRead(BaseModel):
    id: str
    name: str
    base_url: str
    enabled: bool
    models: list[str]
    has_key: bool


def database_path() -> Path:
    return Path(settings.local_model_catalog_path)


def _connect(*, timeout: float = 5.0):
    path = database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=timeout)
    db.row_factory = sqlite3.Row
    return db


def _cipher(*, create: bool = False) -> Fernet:
    path = database_path().with_suffix(".key")
    if create and not path.exists():
        # Writers hold the catalog's SQLite write lock before creating the key.
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
            stream.write(Fernet.generate_key())
            stream.flush()
            os.fsync(stream.fileno())
    try:
        return Fernet(path.read_bytes())
    except (OSError, ValueError):
        raise AppError(ErrorCode.INTERNAL_ERROR, "无法读取本地模型目录的加密密钥", status_code=503) from None


def records() -> list[sqlite3.Row]:
    try:
        if not database_path().is_file():
            return []
        with closing(_connect(timeout=2.0)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'providers'").fetchone():
                return []
            return db.execute("SELECT * FROM providers ORDER BY id").fetchall()
    except (OSError, sqlite3.Error) as exc:
        sqlite_code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
        if sqlite_code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise AppError(
                ErrorCode.INTERNAL_ERROR, "本机模型目录正在被占用，请稍后重试。", status_code=503,
            ) from exc
        raise AppError(
            ErrorCode.INTERNAL_ERROR, "无法读取本机模型目录，请检查目录文件及其访问权限。", status_code=503,
        ) from exc


def public_record(row: sqlite3.Row) -> ProviderRead:
    return ProviderRead(
        id=row["id"], name=row["name"], base_url=row["base_url"],
        enabled=bool(row["enabled"]), models=json.loads(row["models"]), has_key=bool(row["secret"]),
    )


def validate_endpoint(value: str) -> str:
    url = value.strip().rstrip("/")
    try:
        parts = urlsplit(url)
        loopback = parts.hostname in {"localhost", "127.0.0.1", "::1"}
        if (not parts.hostname or parts.username is not None or parts.password is not None
                or parts.query or parts.fragment or "\\" in url or any(char.isspace() for char in url)
                or not (parts.scheme == "https" or (parts.scheme == "http" and loopback))):
            raise ValueError
    except ValueError:
        raise AppError(ErrorCode.VALIDATION_ERROR, "API 地址必须使用 HTTPS，本机回环地址可使用 HTTP", status_code=422) from None
    return url


def save_provider(provider_id: str, payload: ProviderInput) -> ProviderRead:
    url = validate_endpoint(payload.base_url)
    name = payload.name.strip()
    models = list(dict.fromkeys(model.strip() for model in payload.models if model.strip()))
    if not name or any(
        len(model_alias(provider_id, model)) > 120 or "*" in model or any(c.isspace() for c in model)
        for model in models
    ):
        raise AppError(ErrorCode.VALIDATION_ERROR, "供应商名称或模型 ID 无效", status_code=422)
    key = payload.api_key.get_secret_value().strip() if payload.api_key else ""
    with closing(_connect()) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS providers (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, base_url TEXT NOT NULL,
            enabled INTEGER NOT NULL, models TEXT NOT NULL, secret TEXT NOT NULL
        )""")
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT * FROM providers WHERE id = ?", (provider_id,)).fetchone()
        secret = _cipher(create=True).encrypt(key.encode()).decode() if key else (
            old["secret"] if old and old["base_url"] == url else ""
        )
        if old and old["secret"] and old["base_url"] != url and not key:
            raise AppError(ErrorCode.VALIDATION_ERROR, "更改 API 地址时需要重新填写密钥", status_code=422)
        if payload.enabled and (not models or not secret):
            raise AppError(ErrorCode.VALIDATION_ERROR, "启用供应商前请填写密钥和模型 ID", status_code=422)
        db.execute("""INSERT INTO providers VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET name=excluded.name, base_url=excluded.base_url,
            enabled=excluded.enabled, models=excluded.models, secret=excluded.secret""",
            (provider_id, name, url, int(payload.enabled), json.dumps(models), secret))
        return public_record(db.execute("SELECT * FROM providers WHERE id = ?", (provider_id,)).fetchone())


def provider_key(row: sqlite3.Row) -> str:
    if not row["secret"]:
        return ""
    try:
        return _cipher().decrypt(row["secret"].encode()).decode()
    except InvalidToken:
        raise AppError(ErrorCode.INTERNAL_ERROR, "无法解密模型供应商密钥", status_code=503) from None


def model_alias(provider_id: str, model: str) -> str:
    return f"{LOCAL_PREFIX}{provider_id}:{model}"


# ---------------------------------------------------------------------------
# 新 Agent 的默认模型
#
# 存在本地目录库的 `catalog_settings` 里，而不是主库：它和供应商清单是同一份
# 「这台机器接了什么模型」的配置，读写也都在同一个 SQLite 上，不引入新表迁移。
# 没设置时回落到环境变量 `MODEL_NAME`，与本次改动前的行为完全一致。
# ---------------------------------------------------------------------------


def configured_default_model() -> str:
    """目录里保存的默认模型；没设置或目录还没建时返回空串。"""
    if not database_path().is_file():
        return ""
    with closing(_connect()) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'catalog_settings'").fetchone():
            return ""
        row = db.execute(
            "SELECT value FROM catalog_settings WHERE key = ?", (DEFAULT_MODEL_KEY,)
        ).fetchone()
        return str(row["value"]).strip() if row else ""


def normalize_default_model(value: str) -> str:
    """空串表示「不设置」（清掉目录里的值，回落到环境变量）。"""
    model = value.strip()
    if not model:
        return ""
    if len(model) > MAX_MODEL_CHARS or "*" in model or any(char.isspace() for char in model):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "默认模型 ID 无效（不能含空白或 *，最长 120 字符）",
            status_code=422,
        )
    return model


def save_default_model(value: str) -> str:
    model = normalize_default_model(value)
    with closing(_connect()) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS catalog_settings ("
            "key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        if model:
            db.execute(
                "INSERT INTO catalog_settings VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (DEFAULT_MODEL_KEY, model),
            )
        else:
            db.execute("DELETE FROM catalog_settings WHERE key = ?", (DEFAULT_MODEL_KEY,))
    return model


def effective_default_model() -> str:
    """新 Agent 未显式指定模型时用的值：目录设置优先，其次环境变量。"""
    return configured_default_model() or settings.model_name


def default_model_source() -> str:
    """默认模型是从哪来的：`catalog` / `env` / `unset`（都为空，例如 Mock 环境）。"""
    if configured_default_model():
        return "catalog"
    return "env" if settings.model_name else "unset"
