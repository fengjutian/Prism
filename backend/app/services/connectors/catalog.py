"""连接器目录：随代码发布的 JSON，**不放数据库**。

两个理由：

1. 目录是**内容**，跟版本走。放库里意味着每次发版都要跑迁移，改错了还回滚不了；
2. 目录里的 ``mcp_url`` 决定「这个连接器把工具调到哪台服务器」。它必须和代码一起
   被评审，不能被运维在界面上改成一个任意地址。

目录只描述「有什么」，能不能用取决于实例（见 ``instances.py``）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

# 内置目录：backend/app/connector_catalog.json（本文件在 services/connectors/ 下）
DEFAULT_PATH = Path(__file__).resolve().parents[2] / "connector_catalog.json"

# 授权方式。oauth2 在 P1 才实现，P0 建实例时会被明确拒绝（不静默降级）。
AUTH_OAUTH2 = "oauth2"
AUTH_API_KEY = "api_key"
AUTH_PERSONAL_TOKEN = "personal_token"
AUTH_NONE = "none"
AUTH_KINDS = frozenset({AUTH_OAUTH2, AUTH_API_KEY, AUTH_PERSONAL_TOKEN, AUTH_NONE})

_KIND_PATTERN = re.compile(r"^[a-z][a-z0-9-]{1,40}$")

# 端点模板里的占位符：{字段名}，字段名要落在目录声明的凭证字段里。
_TEMPLATE_FIELD_PATTERN = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

# 令牌端点的客户端凭据传递方式。
TOKEN_AUTH_STYLE_POST = "post"
TOKEN_AUTH_STYLE_BASIC = "basic"
TOKEN_AUTH_STYLE_NONE = "none"
TOKEN_AUTH_STYLES = frozenset({TOKEN_AUTH_STYLE_POST, TOKEN_AUTH_STYLE_BASIC, TOKEN_AUTH_STYLE_NONE})


@dataclass(frozen=True)
class CredentialField:
    """前端凭证表单的字段描述（由目录驱动，不手写每个连接器的表单）。"""

    key: str
    label_zh: str
    label_en: str
    field_type: str = "password"
    required: bool = True
    placeholder_zh: str = ""
    placeholder_en: str = ""


@dataclass(frozen=True)
class ConnectorEntry:
    """目录里的一条连接器元数据。"""

    kind: str
    name_zh: str
    name_en: str
    description_zh: str
    description_en: str
    category: str
    auth_kind: str
    mcp_url: str
    doc_url: str
    icon: str
    # 端点模板：占位符 ``{字段名}`` 从凭证渲染。与 ``mcp_url`` 二选一。
    # 用于「厂商按用户/企业签发端点」的服务（如钉钉 MCP 广场），目录里放不下
    # 固定地址，但主机名是固定的——那部分不允许是占位符。
    mcp_url_template: str = ""
    # 自填端点时允许的主机名（精确或子域匹配）。模板条目**必须**声明：
    # 没有它就等于允许用户把 MCP 请求打到任意地址（SSRF）。
    allowed_hosts: tuple[str, ...] = ()
    # 去哪儿拿凭证：手动粘贴 token 的连接器（personal_token / api_key）需要这个链接，
    # 否则用户只能自己上搜索引擎找。OAuth 连接器留空（走授权页）。
    quick_auth_url: str = ""
    # 凭证怎么变成请求头：`header_name: header_prefix + 凭证`
    header_name: str = ""
    header_prefix: str = ""
    # OAuth2 端点（P1）。非 oauth2 的连接器留空。
    authorize_url: str = ""
    token_url: str = ""
    # 令牌端点怎么带客户端凭据：post（默认）/ basic（HTTP Basic，Notion / Figma 这类）
    # / none（公开客户端，只带 client_id，不带 secret——Ardot / 滴答清单这类只支持
    # token_endpoint_auth_method=none 的厂商）
    token_auth_style: str = "post"
    default_scopes: str = ""
    # OAuth metadata discovery (RFC 8414 / RFC 9728). Fixed endpoints above remain
    # the fallback so an unavailable metadata endpoint does not change existing connectors.
    oauth_discovery: bool = False
    oauth_issuer: str = ""
    oauth_resource: str = ""
    # Platform-hosted adapter. This is allowed only when no official remote MCP exists.
    hosted: bool = False
    # 少数厂商要求在授权 URL 上额外带参数（如 Atlassian 的 audience / prompt）
    extra_authorize_params: tuple[tuple[str, str], ...] = field(default_factory=tuple)
    # 固定附加请求头（如部分厂商要求的 X-Skill-Version）
    extra_headers: tuple[tuple[str, str], ...] = field(default_factory=tuple)
    # 凭证位置：默认放 header；少数厂商放在 query（如滴滴 key=...）
    token_query_param: str = ""
    # 哪个凭证字段作为令牌；空表示优先 token，其次第一个字段
    token_credential: str = ""
    # 把其他凭证字段注入 query 参数（query 参数名 -> 凭证字段名，如乐享 company_from）
    query_params_from_credentials: tuple[tuple[str, str], ...] = field(default_factory=tuple)
    credential_fields: tuple[CredentialField, ...] = field(default_factory=tuple)

    def display_name(self, locale: str = "zh") -> str:
        return self.name_en if locale.startswith("en") else self.name_zh

    def to_read(self, locale: str = "zh") -> dict[str, Any]:
        """给 DTO 用的字典。

        **不回传 header_name / header_prefix 之外的任何凭据**；目录本身没有密文。
        """
        english = locale.startswith("en")
        return {
            "kind": self.kind,
            "name": self.display_name(locale),
            "description": self.description_en if english else self.description_zh,
            "category": self.category,
            "auth_kind": self.auth_kind,
            "doc_url": self.doc_url,
            "quick_auth_url": self.quick_auth_url,
            "icon": self.icon,
            "credential_fields": [
                {
                    "key": item.key,
                    "label": item.label_en if english else item.label_zh,
                    "field_type": item.field_type,
                    "required": item.required,
                    "placeholder": item.placeholder_en if english else item.placeholder_zh,
                }
                for item in self.credential_fields
            ],
        }


def catalog_path() -> Path:
    raw = (settings.connector_catalog_path or "").strip()
    return Path(raw) if raw else DEFAULT_PATH


def _require_text(item: dict[str, Any], key: str, *, where: str) -> str:
    value = item.get(key)
    if not isinstance(value, str) or not value.strip():
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"连接器目录 {where} 缺少字段 {key}",
            status_code=500,
        )
    return value.strip()


def _parse_credentials(item: dict[str, Any], *, where: str) -> tuple[CredentialField, ...]:
    raw = item.get("credential_fields") or []
    if not isinstance(raw, list):
        raise AppError(ErrorCode.INTERNAL_ERROR, f"连接器目录 {where} 的 credential_fields 不是数组")
    fields: list[CredentialField] = []
    for spec in raw:
        if not isinstance(spec, dict):
            raise AppError(ErrorCode.INTERNAL_ERROR, f"连接器目录 {where} 的 credential_fields 项不是对象")
        fields.append(
            CredentialField(
                key=_require_text(spec, "key", where=where),
                label_zh=_require_text(spec, "label_zh", where=where),
                label_en=_require_text(spec, "label_en", where=where),
                field_type=str(spec.get("field_type") or "password"),
                required=bool(spec.get("required", True)),
                placeholder_zh=str(spec.get("placeholder_zh") or ""),
                placeholder_en=str(spec.get("placeholder_en") or ""),
            )
        )
    return tuple(fields)


def _parse_pairs(item: dict[str, Any], key: str, *, where: str) -> tuple[tuple[str, str], ...]:
    raw = item.get(key)
    if raw is None:
        return ()
    if not isinstance(raw, dict):
        raise AppError(ErrorCode.INTERNAL_ERROR, f"连接器目录 {where} 的 {key} 不是对象")
    return tuple((str(name), str(value)) for name, value in raw.items())


def _parse_hosts(item: dict[str, Any], *, where: str) -> tuple[str, ...]:
    raw = item.get("allowed_hosts") or []
    if not isinstance(raw, list):
        raise AppError(ErrorCode.INTERNAL_ERROR, f"连接器目录 {where} 的 allowed_hosts 不是数组")
    hosts: list[str] = []
    for value in raw:
        if not isinstance(value, str):
            raise AppError(ErrorCode.INTERNAL_ERROR, f"连接器目录 {where} 的 allowed_hosts 项不是字符串")
        host = value.strip().lower().rstrip(".")
        if not host:
            raise AppError(ErrorCode.INTERNAL_ERROR, f"连接器目录 {where} 的 allowed_hosts 里有空主机名")
        hosts.append(host)
    return tuple(dict.fromkeys(hosts))


def _validate_url_template(
    kind: str,
    template: str,
    allowed_hosts: tuple[str, ...],
    credential_fields: tuple[CredentialField, ...],
) -> None:
    """校验端点模板：占位符要有对应凭证字段，主机名固定且在白名单里。"""
    used = set(_TEMPLATE_FIELD_PATTERN.findall(template))
    known = {field.key for field in credential_fields}
    unknown = sorted(used - known)
    if unknown:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"连接器 {kind} 的 mcp_url_template 引用了未声明的凭证字段：{unknown}",
        )
    if not allowed_hosts:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"连接器 {kind} 用 mcp_url_template 时必须声明 allowed_hosts"
            "（否则等于允许把 MCP 请求打到任意地址）",
        )
    if "://" not in template:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"连接器 {kind} 的 mcp_url_template 必须是 http(s) 绝对地址",
        )
    authority = template.split("://", 1)[1].split("/", 1)[0]
    if not authority:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"连接器 {kind} 的 mcp_url_template 缺少主机名",
        )
    if "{" in authority:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"连接器 {kind} 的 mcp_url_template 的主机名不能是占位符"
            "（主机必须固定，否则 allowed_hosts 形同虚设）",
        )
    skeleton = urlparse(_TEMPLATE_FIELD_PATTERN.sub("x", template))
    if skeleton.scheme not in {"http", "https"} or not skeleton.netloc:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"连接器 {kind} 的 mcp_url_template 必须是 http(s) 绝对地址（当前 {template!r}）",
        )


def _parse_entry(item: Any) -> ConnectorEntry:
    if not isinstance(item, dict):
        raise AppError(ErrorCode.INTERNAL_ERROR, "连接器目录里有一条不是对象")
    kind = _require_text(item, "kind", where="某条")
    if not _KIND_PATTERN.match(kind):
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"连接器目录 kind={kind!r} 不合法（要求 ^[a-z][a-z0-9-]{{1,40}}$）",
        )
    auth_kind = _require_text(item, "auth_kind", where=kind)
    if auth_kind not in AUTH_KINDS:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"连接器 {kind} 的 auth_kind={auth_kind!r} 不在 {sorted(AUTH_KINDS)} 里",
        )
    hosted = bool(item.get("hosted", False))
    mcp_url = str(item.get("mcp_url") or "").strip()
    mcp_url_template = str(item.get("mcp_url_template") or "").strip()
    allowed_hosts = _parse_hosts(item, where=kind)
    credential_fields = _parse_credentials(item, where=kind)
    if hosted:
        if mcp_url or mcp_url_template:
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                f"托管连接器 {kind} 不能同时声明 mcp_url / mcp_url_template",
            )
    else:
        if mcp_url and mcp_url_template:
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                f"连接器 {kind} 不能同时声明 mcp_url 和 mcp_url_template",
            )
        if not mcp_url and not mcp_url_template:
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                f"连接器 {kind} 必须声明 mcp_url 或 mcp_url_template",
            )
    if mcp_url:
        parsed = urlparse(mcp_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                f"连接器 {kind} 的 mcp_url 必须是 http(s) 绝对地址（当前 {mcp_url!r}）",
            )
    if mcp_url_template:
        _validate_url_template(kind, mcp_url_template, allowed_hosts, credential_fields)
    header_name = str(item.get("header_name") or "").strip()
    token_query_param = str(item.get("token_query_param") or "").strip()
    if auth_kind in {AUTH_API_KEY, AUTH_PERSONAL_TOKEN} and not header_name and not token_query_param:
        # 非 OAuth 的授权方式必须说明凭证放在请求头还是 query，否则凭证无处安放。
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"连接器 {kind} 的 auth_kind={auth_kind} 但没有 header_name 或 token_query_param",
        )
    authorize_url = str(item.get("authorize_url") or "").strip()
    token_url = str(item.get("token_url") or "").strip()
    token_auth_style = str(item.get("token_auth_style") or "post").strip()
    oauth_discovery = bool(item.get("oauth_discovery", False))
    oauth_issuer = str(item.get("oauth_issuer") or "").strip()
    oauth_resource = str(item.get("oauth_resource") or "").strip()
    if auth_kind == AUTH_OAUTH2:
        # 显式端点要自洽；只开 discovery 的条目可以没有端点，运行时再发现。
        if authorize_url or token_url:
            for name, value in (("authorize_url", authorize_url), ("token_url", token_url)):
                parsed_endpoint = urlparse(value)
                if parsed_endpoint.scheme not in {"http", "https"} or not parsed_endpoint.netloc:
                    raise AppError(
                        ErrorCode.INTERNAL_ERROR,
                        f"连接器 {kind} 是 oauth2，但 {name} 不是 http(s) 绝对地址",
                    )
        elif not oauth_discovery:
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                f"连接器 {kind} 是 oauth2，既没有 authorize_url / token_url，也没有开启 oauth_discovery",
            )
        if token_auth_style not in TOKEN_AUTH_STYLES:
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                f"连接器 {kind} 的 token_auth_style={token_auth_style!r} 只能是 post / basic / none",
            )
    return ConnectorEntry(
        kind=kind,
        name_zh=_require_text(item, "name_zh", where=kind),
        name_en=_require_text(item, "name_en", where=kind),
        description_zh=str(item.get("description_zh") or ""),
        description_en=str(item.get("description_en") or ""),
        category=str(item.get("category") or "other"),
        auth_kind=auth_kind,
        mcp_url=mcp_url,
        mcp_url_template=mcp_url_template,
        allowed_hosts=allowed_hosts,
        doc_url=str(item.get("doc_url") or ""),
        quick_auth_url=str(item.get("quick_auth_url") or ""),
        icon=str(item.get("icon") or "plug"),
        header_name=header_name,
        header_prefix=str(item.get("header_prefix") or ""),
        token_query_param=token_query_param,
        token_credential=str(item.get("token_credential") or "").strip(),
        authorize_url=authorize_url,
        token_url=token_url,
        token_auth_style=token_auth_style,
        default_scopes=str(item.get("default_scopes") or ""),
        oauth_discovery=oauth_discovery,
        oauth_issuer=oauth_issuer,
        oauth_resource=oauth_resource,
        hosted=hosted,
        extra_authorize_params=_parse_pairs(item, "extra_authorize_params", where=kind),
        extra_headers=_parse_pairs(item, "extra_headers", where=kind),
        query_params_from_credentials=_parse_pairs(item, "query_params_from_credentials", where=kind),
        credential_fields=credential_fields,
    )


@lru_cache(maxsize=8)
def _load(path_str: str) -> tuple[ConnectorEntry, ...]:
    path = Path(path_str)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise AppError(ErrorCode.INTERNAL_ERROR, f"连接器目录不存在：{path}", status_code=500) from exc
    except json.JSONDecodeError as exc:
        raise AppError(ErrorCode.INTERNAL_ERROR, f"连接器目录不是合法 JSON：{exc}", status_code=500) from exc
    items = raw.get("connectors") if isinstance(raw, dict) else None
    if not isinstance(items, list) or not items:
        raise AppError(ErrorCode.INTERNAL_ERROR, f"连接器目录 {path} 里没有 connectors 数组")
    entries: list[ConnectorEntry] = []
    seen: set[str] = set()
    for item in items:
        entry = _parse_entry(item)
        if entry.kind in seen:
            raise AppError(ErrorCode.INTERNAL_ERROR, f"连接器目录里 kind={entry.kind!r} 重复")
        seen.add(entry.kind)
        entries.append(entry)
    return tuple(entries)


def load_catalog() -> tuple[ConnectorEntry, ...]:
    """读目录（按路径缓存；改文件后调 ``clear_catalog_cache()``）。"""
    return _load(str(catalog_path()))


def clear_catalog_cache() -> None:
    _load.cache_clear()


def get_entry(kind: str) -> ConnectorEntry | None:
    for entry in load_catalog():
        if entry.kind == kind:
            return entry
    return None


def require_entry(kind: str) -> ConnectorEntry:
    entry = get_entry(kind)
    if entry is None:
        raise AppError(ErrorCode.NOT_FOUND, f"未知的连接器类型 {kind}", status_code=404)
    return entry
