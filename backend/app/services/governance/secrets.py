"""Secret 的加密存储与运行时替换（V0.4）。

## 只存密文

对称密钥来自 `SECRETS_KEY`（base64 的 32 字节），**不在数据库里**。
没配密钥时写入直接失败（503），不做「先明文存着」这种降级——
一次部署疏忽会变成永久泄露。

加密用 AES-256-GCM，AAD 绑定 `租户 + 名称`：把 A 租户的密文搬到 B 租户的
同名条目下会解密失败，而不是悄悄生效。

## 运行时替换

工具参数里的 `{{secret:NAME}}` 在**执行前一刻**替换成明文：

- 模板本身才是落库的东西（`tool_invocations.arguments`、审批记录、审计都存模板），
  所以数据库与审计日志里永远不会出现明文；
- 替换发生在策略与人工审批**之后**：审批人看到的是「要调用哪个工具、用到哪些 secret」，
  而不是明文；
- Agent 必须显式把该名称写进 `secret_names`，否则 403——工具拿到什么凭据
  不能由模型临时决定。

## 为什么不做「环境变量注入」

把 secret 注入容器环境看起来更通用，但需要改执行器协议（容器 / microVM 两条路径
都要传 env），而且环境变量会被子进程、崩溃转储、`/proc` 轻易读到。
参数级替换的作用域最小，也最容易审计。
"""

from __future__ import annotations

import base64
import binascii
import os
import re
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant
from app.models.entities import Agent, Secret, now_utc
from app.services.governance import keyring

# 占位符：整个名称限制在 ASCII 标识符内，避免「看起来像占位符其实不是」的歧义
PLACEHOLDER = re.compile(r"\{\{secret:([A-Za-z][A-Za-z0-9_.-]{0,119})\}\}")
# 单个 secret 的大小上限：凭据是短字符串，超过这个长度基本是误用
MAX_SECRET_BYTES = 64 * 1024
# 参数递归深度上限：防止构造深层嵌套拖垮替换
MAX_DEPTH = 6

KEY_ENV = "SECRETS_KEY"


def configured() -> bool:
    if settings.secrets_kms_enabled:
        try:
            keyring.provider_from_settings()
        except AppError:
            return False
        return True
    return bool((settings.secrets_key or "").strip())


def _key() -> bytes:
    raw = (settings.secrets_key or "").strip()
    if not raw:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"未配置 {KEY_ENV}：Secret 功能要求先设置一个 base64 的 32 字节密钥",
            status_code=503,
        )
    try:
        key = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"{KEY_ENV} 不是合法的 base64：{exc}",
            status_code=503,
        ) from exc
    if len(key) != 32:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"{KEY_ENV} 解码后必须是 32 字节（当前 {len(key)} 字节）",
            status_code=503,
        )
    return key


def _aad(name: str) -> bytes:
    return f"secret:{current_tenant()}:{name}".encode()


def _envelope_encrypt(plaintext: str, aad: bytes) -> str:
    provider = keyring.provider_from_settings()
    version = provider.active_version
    dek = os.urandom(32)
    wrapped = provider.wrap(dek, version=version, aad=aad)
    nonce = os.urandom(12)
    sealed = AESGCM(dek).encrypt(nonce, plaintext.encode("utf-8"), aad)
    return (
        f"{keyring.ENVELOPE_PREFIX}{version}:{wrapped}:"
        f"{base64.b64encode(nonce).decode()}:{base64.b64encode(sealed).decode()}"
    )


def _envelope_decrypt(ciphertext: str, aad: bytes, *, label: str) -> str:
    parts = ciphertext.split(":")
    if len(parts) != 5:
        raise AppError(ErrorCode.INTERNAL_ERROR, f"无法解密 {label}：信封格式错误", status_code=500)
    _, version_raw, wrapped, nonce_b64, sealed_b64 = parts
    try:
        version = int(version_raw)
    except ValueError as exc:
        raise AppError(ErrorCode.INTERNAL_ERROR, f"无法解密 {label}：信封版本非法", status_code=500) from exc
    try:
        provider = keyring.provider_from_settings()
        dek = provider.unwrap(wrapped, version=version, aad=aad)
        nonce = base64.b64decode(nonce_b64, validate=True)
        sealed = base64.b64decode(sealed_b64, validate=True)
        return AESGCM(dek).decrypt(nonce, sealed, aad).decode("utf-8")
    except AppError:
        raise
    except Exception as exc:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"无法解密 {label}：密钥变了，或者密文被移动过",
            status_code=500,
        ) from exc


def encrypt_for_aad(plaintext: str, aad: bytes) -> str:
    """按调用方给的 AAD 加密，返回 `base64(nonce).base64(ciphertext)`。

    渠道配置与 Secret 共用 `SECRETS_KEY`，但 AAD 不同：Secret 绑定
    `secret:租户:名称`，渠道字段绑定 `channel:租户:渠道:字段`。把密文从
    一个作用域搬到另一个作用域会解密失败，而不是拿着别人的凭据发消息。

    打开 `SECRETS_KMS_ENABLED` 后走信封格式 `env:<版本>:<wrapped>:<nonce>:<cipher>`；
    关闭时行为与旧版逐字节一致。
    """
    if len(plaintext.encode("utf-8")) > MAX_SECRET_BYTES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"secret 超过大小上限（{MAX_SECRET_BYTES} 字节）",
            status_code=422,
        )
    if settings.secrets_kms_enabled:
        return _envelope_encrypt(plaintext, aad)
    nonce = os.urandom(12)
    sealed = AESGCM(_key()).encrypt(nonce, plaintext.encode("utf-8"), aad)
    return f"{base64.b64encode(nonce).decode()}.{base64.b64encode(sealed).decode()}"


def decrypt_for_aad(ciphertext: str, aad: bytes, *, label: str = "secret") -> str:
    """`encrypt_for_aad` 的逆操作；失败原因统一模糊化。

    先看信封前缀：KMS 密文按版本解，旧版 `nonce.cipher` 继续用 `SECRETS_KEY`，
    所以轮换期两种密文可以并存。
    """
    if ciphertext.startswith(keyring.ENVELOPE_PREFIX):
        return _envelope_decrypt(ciphertext, aad, label=label)
    try:
        nonce_b64, sealed_b64 = ciphertext.split(".", 1)
        nonce = base64.b64decode(nonce_b64, validate=True)
        sealed = base64.b64decode(sealed_b64, validate=True)
        return AESGCM(_key()).decrypt(nonce, sealed, aad).decode("utf-8")
    except AppError:
        raise
    except Exception as exc:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"无法解密 {label}：密钥变了，或者密文被移动过",
            status_code=500,
        ) from exc


def encrypt_value(name: str, plaintext: str) -> str:
    """返回 `base64(nonce).base64(ciphertext)`。"""
    return encrypt_for_aad(plaintext, _aad(name))


def decrypt_value(name: str, ciphertext: str) -> str:
    return decrypt_for_aad(ciphertext, _aad(name), label=f"secret {name}")


def list_secrets(db: Session) -> list[Secret]:
    return list(db.scalars(select(Secret).order_by(Secret.name)).all())


def get_by_name(db: Session, name: str) -> Secret | None:
    return db.scalars(select(Secret).where(Secret.name == name)).first()


def upsert_secret(db: Session, *, name: str, value: str, actor: str | None = None) -> Secret:
    """创建或轮换。同名再写一次就是轮换，不产生新行。"""
    if not name or len(name) > 120:
        raise AppError(ErrorCode.VALIDATION_ERROR, "secret 名称长度必须是 1..120", status_code=422)
    if not value:
        raise AppError(ErrorCode.VALIDATION_ERROR, "secret 值不能为空", status_code=422)

    record = get_by_name(db, name)
    ciphertext = encrypt_value(name, value)
    if record is None:
        record = Secret(
            name=name,
            ciphertext=ciphertext,
            created_by=actor,
            created_at=now_utc(),
        )
        db.add(record)
    else:
        record.ciphertext = ciphertext
        record.key_version = (record.key_version or 1) + 1
        record.updated_at = now_utc()
    db.flush()
    return record


def delete_secret(db: Session, secret_id: str) -> None:
    record = db.get(Secret, secret_id)
    if record is None:
        raise AppError(ErrorCode.NOT_FOUND, "secret 不存在", status_code=404)
    db.delete(record)
    db.flush()


def assert_secrets_exist(db: Session, names: list[str]) -> None:
    """校验 Agent 绑定的是否都存在——和技能绑定同一套规矩：写错名字当场报错。

    只报名字，不报值；也不区分「不存在」与「不属于本租户」。
    """
    unique = sorted({name for name in names if name})
    if not unique:
        return
    found = set(db.scalars(select(Secret.name).where(Secret.name.in_(unique))).all())
    missing = [name for name in unique if name not in found]
    if missing:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"secret 不存在：{', '.join(missing)}",
            status_code=422,
        )


def _substitute(text: str, resolver) -> tuple[str, list[str]]:
    used: list[str] = []

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        used.append(name)
        return resolver(name)

    return PLACEHOLDER.sub(replace, text), used


def resolve_arguments(
    db: Session, agent: Agent, arguments: dict[str, Any], *, max_depth: int = MAX_DEPTH
) -> tuple[dict[str, Any], list[str]]:
    """把参数里的占位符换成明文，返回 (新参数, 用到的 secret 名)。

    失败一律抛 `secret_forbidden`：不区分「名称不存在」与「未授权」，
    避免把租户里有哪些 secret 变成可探测的信息。
    """
    allowed = set(agent.secret_names or [])
    used: list[str] = []
    cache: dict[str, str] = {}

    def fetch(name: str) -> str:
        if name not in allowed:
            raise AppError(
                ErrorCode.SECRET_FORBIDDEN,
                f"Agent 未授权使用 secret {name}",
                status_code=403,
            )
        if name in cache:
            return cache[name]
        record = get_by_name(db, name)
        if record is None:
            raise AppError(
                ErrorCode.SECRET_FORBIDDEN,
                f"secret {name} 不存在或未授权",
                status_code=403,
            )
        value = decrypt_value(record.name, record.ciphertext)
        cache[name] = value
        return value

    def walk(value: Any, depth: int = 0) -> Any:
        if depth > max_depth:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "工具参数嵌套过深，无法解析 secret 占位符",
                status_code=422,
            )
        if isinstance(value, str):
            replaced, names = _substitute(value, fetch)
            used.extend(names)
            return replaced
        if isinstance(value, dict):
            return {key: walk(item, depth + 1) for key, item in value.items()}
        if isinstance(value, list):
            return [walk(item, depth + 1) for item in value]
        return value

    resolved = walk(arguments)
    return resolved, used
