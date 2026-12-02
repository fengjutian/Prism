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


def _connect():
    path = database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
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
    if not database_path().is_file():
        return []
    with closing(_connect()) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'providers'").fetchone():
            return []
        return db.execute("SELECT * FROM providers ORDER BY id").fetchall()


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
