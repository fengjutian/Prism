"""Machine-local configuration shared by the model directory and gateway."""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.model_capabilities import (
    CAPABILITIES_SCHEMA_VERSION,
    ModelCapabilities,
    parse_capabilities,
    schema_version_of,
)

LOCAL_PREFIX = "local:"
DEFAULT_MODEL_KEY = "default_model"
FAILOVER_POLICY_KEY = "failover_policy"
# 与 Agent.model 的列宽一致：写进来的默认模型必须能落到这一列。
MAX_MODEL_CHARS = 120


class CapabilityBlock(BaseModel):
    """目录库里存的「能力块」。

    - `default`：这个供应商的默认能力（对它的所有模型生效）；
    - `models`：按模型 id 覆盖（`{"gpt-4o": {...}}`）。

    能力本身用 `ModelCapabilities`（`extra="forbid"`）：写错一个字段名，
    整份配置在**保存时**就被拒（422），不会存成半截数据。
    """

    model_config = ConfigDict(extra="forbid")
    version: int = CAPABILITIES_SCHEMA_VERSION
    default: ModelCapabilities | None = None
    models: dict[str, ModelCapabilities] = Field(default_factory=dict)


class ProviderInput(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    name: str = Field(min_length=1, max_length=80)
    base_url: str = Field(min_length=1, max_length=512)
    api_key: SecretStr | None = None
    enabled: bool = False
    models: list[str] = Field(default_factory=list, max_length=200)
    # 能力配置：存进目录库，优先于环境变量里的能力标记。
    capabilities: CapabilityBlock | None = None


class ProviderRead(BaseModel):
    id: str
    name: str
    base_url: str
    enabled: bool
    models: list[str]
    has_key: bool
    # 能力块（原样回读，不含任何凭据）。
    capabilities: dict[str, Any] = Field(default_factory=dict)


class FailoverRule(BaseModel):
    """One logical model and its ordered fallback chain."""

    id: str = Field(default_factory=lambda: uuid4().hex, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    primary_model: str = Field(default="", max_length=MAX_MODEL_CHARS)
    fallback_models: list[str] = Field(default_factory=list, max_length=10)


class FailoverPolicy(BaseModel):
    """Machine-local failover rules. Primary models must be unique."""

    rules: list[FailoverRule] = Field(default_factory=list, max_length=20)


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
                ErrorCode.INTERNAL_ERROR,
                "本机模型目录正在被占用，请稍后重试。",
                status_code=503,
            ) from exc
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "无法读取本机模型目录，请检查目录文件及其访问权限。",
            status_code=503,
        ) from exc


def public_record(row: sqlite3.Row) -> ProviderRead:
    return ProviderRead(
        id=row["id"],
        name=row["name"],
        base_url=row["base_url"],
        enabled=bool(row["enabled"]),
        models=json.loads(row["models"]),
        has_key=bool(row["secret"]),
        capabilities=_row_capabilities(row),
    )


def _row_capabilities(row: sqlite3.Row) -> dict[str, Any]:
    """读一行里的能力块。

    **老库没有这一列**（表是 `CREATE TABLE IF NOT EXISTS` 建的，不会重建），
    所以这里不能假设列存在；存的值坏了也只当没有——能力读不出来不该
    让整个供应商列表挂掉。
    """
    try:
        raw = row["capabilities"]
    except (IndexError, KeyError):
        return {}
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def validate_endpoint(value: str) -> str:
    url = value.strip().rstrip("/")
    try:
        parts = urlsplit(url)
        loopback = parts.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
            or "\\" in url
            or any(char.isspace() for char in url)
            or not (parts.scheme == "https" or (parts.scheme == "http" and loopback))
        ):
            raise ValueError
    except ValueError:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "API 地址必须使用 HTTPS，本机回环地址可使用 HTTP",
            status_code=422,
        ) from None
    return url


def _ensure_provider_columns(db) -> None:
    """老库缺列时补上。

    `providers` 表用 `CREATE TABLE IF NOT EXISTS` 建：**代码更新不会重建表**，
    所以加列必须自己 ALTER。先查列在不在，不能假设都是新库。
    """
    columns = {row["name"] for row in db.execute("PRAGMA table_info(providers)")}
    if "capabilities" not in columns:
        db.execute("ALTER TABLE providers ADD COLUMN capabilities TEXT NOT NULL DEFAULT '{}'")


def _dump_capabilities(block: CapabilityBlock | None) -> str:
    if block is None:
        return "{}"
    return json.dumps(block.model_dump(exclude_none=True, mode="json"), ensure_ascii=False, sort_keys=True)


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
            enabled INTEGER NOT NULL, models TEXT NOT NULL, secret TEXT NOT NULL,
            capabilities TEXT NOT NULL DEFAULT '{}'
        )""")
        _ensure_provider_columns(db)
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT * FROM providers WHERE id = ?", (provider_id,)).fetchone()
        # **不传 capabilities = 不动能力**：调用方（还没做能力界面的前端）
        # 改一次供应商就把能力清空，用户连重新填的地方都没有。
        # 要清空就显式传一个空能力块。
        capabilities = (
            _dump_capabilities(payload.capabilities)
            if payload.capabilities is not None
            else json.dumps(_row_capabilities(old) if old else {}, ensure_ascii=False, sort_keys=True)
        )
        secret = (
            _cipher(create=True).encrypt(key.encode()).decode()
            if key
            else (old["secret"] if old and old["base_url"] == url else "")
        )
        if old and old["secret"] and old["base_url"] != url and not key:
            raise AppError(ErrorCode.VALIDATION_ERROR, "更改 API 地址时需要重新填写密钥", status_code=422)
        if payload.enabled and (not models or not secret):
            raise AppError(ErrorCode.VALIDATION_ERROR, "启用供应商前请填写密钥和模型 ID", status_code=422)
        db.execute(
            """INSERT INTO providers
            (id, name, base_url, enabled, models, secret, capabilities)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET name=excluded.name, base_url=excluded.base_url,
            enabled=excluded.enabled, models=excluded.models, secret=excluded.secret,
            capabilities=excluded.capabilities""",
            (provider_id, name, url, int(payload.enabled), json.dumps(models), secret, capabilities),
        )
        return public_record(db.execute("SELECT * FROM providers WHERE id = ?", (provider_id,)).fetchone())


def catalog_capabilities(provider_id: str, model: str, *, strict: bool = False) -> ModelCapabilities | None:
    """目录库里配的「这个供应商的这个模型」的能力。

    没配返回 None（调用方回落到环境变量）。

    `provider_id` 可以带 `local:` 前缀——注册表里就是这么用的
    （`local:<供应商 id>`），这里统一剥掉。

    **两种读取行为**（`strict`）：

    - `strict=False`（默认，运行期用）：容错。未知字段丢掉，已知字段照读；
      版本比当前新就读不懂（返回 None）——宁可回落，也别瞎解释。
    - `strict=True`：照实读。未知字段 / 读不懂的版本直接报错，
      用来在保存前校验一份配置。
    """
    catalog_id = provider_id[len(LOCAL_PREFIX) :] if provider_id.startswith(LOCAL_PREFIX) else provider_id
    row = next((row for row in records() if row["id"] == catalog_id), None)
    if row is None:
        return None
    block = _row_capabilities(row)
    if not block:
        return None
    version = schema_version_of(block)
    if version is not None and version > CAPABILITIES_SCHEMA_VERSION:
        if strict:
            raise ValueError(f"能力配置版本过新：{version} > {CAPABILITIES_SCHEMA_VERSION}")
        return None
    models = block.get("models")
    entry: dict[str, Any] | None = None
    if isinstance(models, dict):
        candidate = models.get(model)
        if isinstance(candidate, dict):
            entry = candidate
    if entry is None:
        default = block.get("default")
        if isinstance(default, dict):
            entry = default
    if entry is None:
        return None
    return parse_capabilities(entry, strict=strict)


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
        row = db.execute("SELECT value FROM catalog_settings WHERE key = ?", (DEFAULT_MODEL_KEY,)).fetchone()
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
        db.execute("CREATE TABLE IF NOT EXISTS catalog_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        if model:
            db.execute(
                "INSERT INTO catalog_settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (DEFAULT_MODEL_KEY, model),
            )
        else:
            db.execute("DELETE FROM catalog_settings WHERE key = ?", (DEFAULT_MODEL_KEY,))
    return model


def configured_failover_policy() -> FailoverPolicy:
    """Read the configured failover chain without creating the catalog."""

    try:
        if not database_path().is_file():
            return FailoverPolicy()
        with closing(_connect(timeout=2.0)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'catalog_settings'").fetchone():
                return FailoverPolicy()
            row = db.execute("SELECT value FROM catalog_settings WHERE key = ?", (FAILOVER_POLICY_KEY,)).fetchone()
    except (OSError, sqlite3.Error):
        return FailoverPolicy()
    if row is None:
        return FailoverPolicy()
    try:
        payload = json.loads(row["value"])
        if isinstance(payload, dict) and "rules" not in payload and "primary_model" in payload:
            # V1 stored one flat rule. Promote it in memory; the next save writes V2.
            payload = {"rules": [payload] if payload.get("primary_model") else []}
        return FailoverPolicy.model_validate(payload)
    except (ValueError, TypeError):
        return FailoverPolicy()


def save_failover_policy(policy: FailoverPolicy) -> FailoverPolicy:
    """Validate and persist multiple ordered chains of enabled model aliases."""

    enabled = {
        model_alias(row["id"], model)
        for row in records()
        if row["enabled"]
        for model in public_record(row).models
    }
    rules: list[FailoverRule] = []
    seen_primary: set[str] = set()
    for rule in policy.rules:
        primary = rule.primary_model.strip()
        fallbacks = list(dict.fromkeys(model.strip() for model in rule.fallback_models if model.strip()))
        values = [primary, *fallbacks] if primary else fallbacks
        if any(
            len(model) > MAX_MODEL_CHARS or "*" in model or any(char.isspace() for char in model)
            for model in values
        ):
            raise AppError(ErrorCode.VALIDATION_ERROR, "故障转移模型 ID 无效", status_code=422)
        if not primary:
            raise AppError(ErrorCode.VALIDATION_ERROR, "每条切换规则都必须选择主模型", status_code=422)
        if primary in seen_primary:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"主模型存在重复规则：{primary}", status_code=422)
        if primary in fallbacks:
            raise AppError(ErrorCode.VALIDATION_ERROR, "主模型不能同时作为备用模型", status_code=422)
        missing = [model for model in values if model not in enabled]
        if missing:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"故障转移模型未启用：{missing[0]}", status_code=422)
        seen_primary.add(primary)
        rules.append(FailoverRule(id=rule.id, primary_model=primary, fallback_models=fallbacks))
    saved = FailoverPolicy(rules=rules)
    with closing(_connect()) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS catalog_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        if saved.rules:
            db.execute(
                "INSERT INTO catalog_settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (FAILOVER_POLICY_KEY, saved.model_dump_json()),
            )
        else:
            db.execute("DELETE FROM catalog_settings WHERE key = ?", (FAILOVER_POLICY_KEY,))
    return saved


def effective_default_model() -> str:
    """新 Agent 未显式指定模型时用的值：目录设置优先，其次环境变量。"""
    return configured_default_model() or settings.model_name


def default_model_source() -> str:
    """默认模型是从哪来的：`catalog` / `env` / `unset`（都为空，例如 Mock 环境）。"""
    if configured_default_model():
        return "catalog"
    return "env" if settings.model_name else "unset"
