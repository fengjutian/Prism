"""降级登记表：把「这台部署上哪些能力是降级的」变成一个可查的快照。

## 为什么要有它

降级散落在上传、OCR、嵌入后端、PDF / Office 解析、文档预览、头像、浏览器、
git 工作区、LDAP / OAuth / OIDC 登录、限流、密钥、OTLP 导出这些模块里，
每处都只发一条日志。
日志能回答「刚才发生了什么」，但回答不了「现在整体处于什么状态」——
运维装完依赖后想知道「还有哪些功能是残的」，只能一个个去点。

所以这里补一个**只读快照**：启动期就已经确定的部署级降级，集中登记、按需探测。

## 两种降级，不要混

- **部署级**：依赖装没装、密钥配没配。开机就定了，可以探测、可以快照——
  就是本模块负责的部分；
- **请求级**：技能被删、检索失败、熔断打开。只有跑到那一步才知道，
  没有稳定的查询时机，应该走日志与运行事件，不要塞进这里假装是「系统状态」。

把两者混在一张表里，会让「重试一次就好了」和「装个依赖就好了」看起来一样。

## 边界

- **不探测外部服务**：不 ping 模型上游、不连数据库。健康检查自己超时，
  比没有健康检查更糟；
- **不做自动修复**：只报「缺什么、怎么补」，装不装是运维的事；
- **不持久化**：每次调用现算。当前是进程内探测，成本可以忽略。
"""

from __future__ import annotations

import importlib.util
import logging
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from app.core.config import settings
from app.models.entities import now_utc

logger = logging.getLogger(__name__)

# 能力状态。`disabled` 与 `degraded` 要分开：
# 「默认关闭」是产品决定，「装了但坏了」才是故障——混在一起会让看板永远红着。
AVAILABLE = "available"
DEGRADED = "degraded"
DISABLED = "disabled"
UNKNOWN = "unknown"


@dataclass(frozen=True)
class ProbeResult:
    """一次探测的结论：状态 + 给人看的原因。"""

    status: str
    reason: str = ""


@dataclass(frozen=True)
class Capability:
    """一项可选能力，以及它「坏掉」时的降级行为。"""

    id: str
    area: str
    label: str
    # 降级实现的落点：故障排查从这里开始看
    location: str
    # 怎么恢复：只给命令/配置，不自动执行
    fix: str
    probe: Callable[[], ProbeResult]


def _module_available(name: str) -> bool:
    # 点分路径（如 `opentelemetry.exporter.otlp...`）在父包缺失时
    # find_spec 会抛 ModuleNotFoundError，不能让它把整项探测变成 unknown。
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):  # pragma: no cover - 取决于部署环境
        return False


def _probe_multipart() -> ProbeResult:
    from app.api.uploads import multipart_available  # noqa: PLC0415 - 探测时才导入

    if multipart_available():
        return ProbeResult(AVAILABLE)
    return ProbeResult(
        DEGRADED,
        "未安装 python-multipart：五个上传端点返回 501，其余接口正常",
    )


def _probe_ocr() -> ProbeResult:
    from app.services.knowledge_base.ocr import (  # noqa: PLC0415
        DisabledOcrProvider,
        get_ocr_provider,
    )

    provider = get_ocr_provider()
    if isinstance(provider, DisabledOcrProvider):
        return ProbeResult(DEGRADED, provider.reason)
    if provider.name == "pytesseract":
        # pytesseract 只是胶水：真正干活的是系统 tesseract，图片要 Pillow，
        # PDF 要先渲染成位图。缺哪一层就残哪一块，不能笼统报「正常」。
        if shutil.which("tesseract") is None:
            return ProbeResult(
                DEGRADED,
                "已配置 pytesseract，但系统 PATH 里没有 tesseract：OCR 全部失败",
            )
        if not _module_available("PIL"):
            return ProbeResult(
                DEGRADED,
                "pytesseract 缺 Pillow：图片扫描件无法识别",
            )
        if not _module_available("pypdfium2"):
            return ProbeResult(
                DEGRADED,
                "pytesseract 可识别图片，但未安装 pypdfium2：扫描版 PDF 无法识别",
            )
    return ProbeResult(AVAILABLE, f"引擎：{provider.name}")


def _probe_embedding() -> ProbeResult:
    from app.services.knowledge_base import embeddings  # noqa: PLC0415

    backend = embeddings.configured_backend()
    if backend in {"local-hash", "local_hash", "hash", "local"}:
        return ProbeResult(AVAILABLE, "local-hash（零依赖）")
    if backend == "onnx":
        return _probe_onnx_embedding()
    if backend == "remote":
        return _probe_remote_embedding()
    return ProbeResult(
        DEGRADED,
        f"未知的嵌入后端：{backend}（检索会报 500；可用：local-hash / onnx / remote）",
    )


def _probe_onnx_embedding() -> ProbeResult:
    missing: list[str] = []
    if not _module_available("onnxruntime"):
        missing.append("onnxruntime")
    if not _module_available("tokenizers"):
        missing.append("tokenizers")
    model_path = (settings.knowledge_onnx_model_path or "").strip()
    tokenizer_path = (settings.knowledge_onnx_tokenizer_path or "").strip()
    if not model_path:
        missing.append("KNOWLEDGE_ONNX_MODEL_PATH")
    elif not Path(model_path).is_file():
        missing.append("模型文件（路径不存在）")
    if not tokenizer_path:
        missing.append("KNOWLEDGE_ONNX_TOKENIZER_PATH")
    elif not Path(tokenizer_path).is_file():
        missing.append("tokenizer 文件（路径不存在）")
    if not missing:
        return ProbeResult(AVAILABLE, "onnx")
    return ProbeResult(
        DEGRADED,
        f"KNOWLEDGE_EMBEDDING_BACKEND=onnx，但缺少 {' / '.join(missing)}：检索回 424",
    )


def _probe_remote_embedding() -> ProbeResult:
    base_url = (settings.knowledge_remote_embedding_base_url or "").strip()
    model = (settings.knowledge_remote_embedding_model or "").strip()
    api_key = (settings.knowledge_remote_embedding_api_key or "").strip()
    missing = [
        name
        for name, value in (
            ("KNOWLEDGE_REMOTE_EMBEDDING_BASE_URL", base_url),
            ("KNOWLEDGE_REMOTE_EMBEDDING_MODEL", model),
            ("KNOWLEDGE_REMOTE_EMBEDDING_API_KEY", api_key),
        )
        if not value
    ]
    if missing:
        return ProbeResult(
            DEGRADED,
            f"KNOWLEDGE_EMBEDDING_BACKEND=remote，但缺少 {', '.join(missing)}：检索回 503",
        )
    if urlsplit(base_url).scheme != "https" or urlsplit(base_url).username is not None:
        return ProbeResult(
            DEGRADED,
            "远程 Embedding 地址必须是 https 且不能带用户名：检索回 503",
        )
    return ProbeResult(AVAILABLE, f"remote：{model}（不探测连通性）")


def _probe_git() -> ProbeResult:
    from app.services.git.repo import git_available  # noqa: PLC0415

    if git_available():
        return ProbeResult(AVAILABLE)
    return ProbeResult(
        DEGRADED,
        "系统 PATH 里没有 git：工作区仓库操作回 501，其余功能不受影响",
    )


def _sqlite_has_fts5() -> bool:
    """当前 Python 的 sqlite3 有没有编 FTS5。用内存库试建一张虚表，不落盘。"""
    import sqlite3  # noqa: PLC0415 - 只有探测时才需要

    try:
        with sqlite3.connect(":memory:") as connection:
            connection.execute("CREATE VIRTUAL TABLE probe_fts USING fts5(x)")
    except sqlite3.Error:
        return False
    return True


def _probe_artifact_fts() -> ProbeResult:
    from app.services.artifacts import index  # noqa: PLC0415

    if not index.index_enabled():
        return ProbeResult(DISABLED, "ARTIFACT_INDEX_ENABLED=false（产物内容索引整体关闭）")
    if not index.fts_enabled():
        return ProbeResult(DISABLED, "ARTIFACT_FTS_ENABLED=false（退回子串召回，不是故障）")
    if _sqlite_has_fts5():
        return ProbeResult(AVAILABLE)
    return ProbeResult(
        DEGRADED,
        "当前 SQLite 未编译 FTS5：产物全文索引禁用，子串召回照常",
    )


def _probe_pdf_parse() -> ProbeResult:
    if _module_available("pypdf"):
        return ProbeResult(AVAILABLE)
    return ProbeResult(
        DEGRADED,
        "未安装 pypdf：PDF 导入回 501，其它格式不受影响",
    )


def _probe_office_parse() -> ProbeResult:
    missing = [
        label
        for label, module in (("python-docx", "docx"), ("openpyxl", "openpyxl"))
        if not _module_available(module)
    ]
    if not missing:
        return ProbeResult(AVAILABLE)
    return ProbeResult(
        DEGRADED,
        f"未安装 {' / '.join(missing)}：对应的 docx / xlsx 导入回 501",
    )


def _probe_doc_preview() -> ProbeResult:
    from app.services.artifacts.doc_edit import docx_available  # noqa: PLC0415

    if docx_available():
        return ProbeResult(AVAILABLE)
    return ProbeResult(
        DEGRADED,
        "未安装 python-docx：.docx 预览 / 编辑回 422，其它格式不受影响",
    )


def _probe_ldap() -> ProbeResult:
    from app.services.identity import ldap_auth  # noqa: PLC0415

    if not ldap_auth.enabled():
        return ProbeResult(DISABLED, "LDAP_ENABLED=false（默认关闭，不是故障）")
    missing = [
        name
        for name, value in (
            ("LDAP_URL", settings.ldap_url),
            ("LDAP_USER_DN_TEMPLATE", settings.ldap_user_dn_template),
        )
        if not (value or "").strip()
    ]
    if missing:
        return ProbeResult(
            DEGRADED,
            f"已启用 LDAP 但缺少 {', '.join(missing)}：LDAP 登录回 503",
        )
    if "{username}" not in settings.ldap_user_dn_template:
        return ProbeResult(
            DEGRADED,
            "LDAP_USER_DN_TEMPLATE 缺少 {username} 占位符：LDAP 登录回 503",
        )
    if not _module_available("ldap3"):
        return ProbeResult(
            DEGRADED,
            "未安装 ldap3：LDAP 登录回 503，密码登录不受影响",
        )
    return ProbeResult(AVAILABLE)


def _probe_otlp() -> ProbeResult:
    if not settings.otel_enabled:
        return ProbeResult(DISABLED, "OTEL_ENABLED=false（默认关闭，不是故障）")
    if not (settings.otel_exporter_otlp_endpoint or "").strip():
        return ProbeResult(
            DEGRADED,
            "OTEL_ENABLED=true 但未配置 OTEL_EXPORTER_OTLP_ENDPOINT：trace / 指标无处可送",
        )
    if not _module_available("opentelemetry.exporter.otlp.proto.http.trace_exporter"):
        return ProbeResult(
            DEGRADED,
            "未安装 opentelemetry-exporter-otlp：span 与指标被丢弃，只剩日志",
        )
    return ProbeResult(AVAILABLE)


def _probe_oauth() -> ProbeResult:
    from app.services.identity import oauth_login  # noqa: PLC0415

    if not oauth_login.enabled():
        return ProbeResult(DISABLED, "OAUTH_LOGIN_ENABLED=false（默认关闭，不是故障）")
    missing = [
        name
        for name, value in (
            ("OAUTH_AUTHORIZE_URL", settings.oauth_authorize_url),
            ("OAUTH_TOKEN_URL", settings.oauth_token_url),
            ("OAUTH_USERINFO_URL", settings.oauth_userinfo_url),
            ("OAUTH_CLIENT_ID", settings.oauth_client_id),
            ("OAUTH_CLIENT_SECRET", settings.oauth_client_secret),
        )
        if not (value or "").strip()
    ]
    if missing:
        return ProbeResult(
            DEGRADED,
            f"已启用 OAuth 登录但缺少 {', '.join(missing)}：登录回 503",
        )
    return ProbeResult(AVAILABLE)


def _probe_oidc() -> ProbeResult:
    pairs = (
        ("OIDC_ISSUER", settings.oidc_issuer),
        ("OIDC_AUDIENCE", settings.oidc_audience),
        ("OIDC_JWKS_URL", settings.oidc_jwks_url),
    )
    missing = [name for name, value in pairs if not (value or "").strip()]
    if len(missing) == len(pairs):
        return ProbeResult(DISABLED, "未配置 OIDC（API Key / 密码登录照常）")
    if missing:
        return ProbeResult(
            DEGRADED,
            f"OIDC 配置不完整，缺 {', '.join(missing)}：JWT 登录回 401",
        )
    return ProbeResult(AVAILABLE, "不探测 IdP 连通性")


def _probe_pillow() -> ProbeResult:
    if _module_available("PIL"):
        return ProbeResult(AVAILABLE)
    return ProbeResult(DEGRADED, "未安装 Pillow")


def _probe_browser() -> ProbeResult:
    from app.services.browser.profiles import browser_enabled  # noqa: PLC0415

    if not browser_enabled():
        return ProbeResult(DISABLED, "BROWSER_ENABLED=false（默认关闭，不是故障）")
    if not _module_available("octop_browser"):
        return ProbeResult(
            DEGRADED,
            "BROWSER_ENABLED=true 但未安装 octop-browser：browser.* 工具不会注册",
        )
    return ProbeResult(AVAILABLE)


def _probe_web() -> ProbeResult:
    from app.services.tooling.web_tools import web_search_available  # noqa: PLC0415

    search = web_search_available()
    fetch = settings.web_fetch_enabled
    provider = (settings.web_search_provider or "").strip().lower()
    if provider and not search:
        return ProbeResult(
            DEGRADED,
            f"WEB_SEARCH_PROVIDER={provider} 但密钥缺失或 provider 不认识："
            "web_search 不注册（web_fetch 不受影响）",
        )
    if not fetch and not search:
        return ProbeResult(DISABLED, "WEB_FETCH_ENABLED=false 且未配置搜索服务")
    names = [name for name, ok in (("web_search", search), ("web_fetch", fetch)) if ok]
    return ProbeResult(AVAILABLE, f"已注册：{', '.join(names)}")


def _probe_secrets() -> ProbeResult:
    from app.services.governance import secrets  # noqa: PLC0415

    if secrets.configured():
        return ProbeResult(AVAILABLE)
    return ProbeResult(
        DEGRADED,
        "未配置 SECRETS_KEY：Secret 与渠道凭据写入返回 503（不降级成明文）",
    )


# 登记顺序就是接口返回顺序：按「用户先碰到哪个」排，不是按字母。
CAPABILITIES: tuple[Capability, ...] = (
    Capability(
        id="upload.multipart",
        area="上传",
        label="文件上传（知识库 / 技能包 / 插件包 / MCP 包 / 头像）",
        location="backend/app/api/uploads.py",
        fix="pip install python-multipart 后重启",
        probe=_probe_multipart,
    ),
    Capability(
        id="knowledge.ocr",
        area="知识库",
        label="扫描件 OCR",
        location="backend/app/services/knowledge_base/ocr.py",
        fix="KNOWLEDGE_OCR_PROVIDER=local 并安装 rapidocr、pymupdf 后重启",
        probe=_probe_ocr,
    ),
    Capability(
        id="knowledge.pdf_parse",
        area="知识库",
        label="PDF 文本抽取",
        location="backend/app/services/knowledge_base/parsing.py",
        fix="pip install pypdf 后重启（降级期间 PDF 导入回 501）",
        probe=_probe_pdf_parse,
    ),
    Capability(
        id="knowledge.office_parse",
        area="知识库",
        label="docx / xlsx 文本抽取",
        location="backend/app/services/knowledge_base/parsing.py",
        fix="pip install python-docx openpyxl 后重启（降级期间对应格式导入回 501）",
        probe=_probe_office_parse,
    ),
    Capability(
        id="knowledge.embedding",
        area="知识库",
        label="嵌入后端（local-hash / onnx / remote）",
        location="backend/app/services/knowledge_base/embeddings.py",
        fix="按后端补齐：onnx 装 requirements-onnx.txt 并配模型路径；remote 配好 HTTPS 地址 / 模型 / 密钥",
        probe=_probe_embedding,
    ),
    Capability(
        id="artifact.doc_preview",
        area="产物",
        label="docx 预览 / 编辑",
        location="backend/app/services/artifacts/doc_edit.py",
        fix="pip install python-docx 后重启（降级期间 .docx 预览回 422）",
        probe=_probe_doc_preview,
    ),
    Capability(
        id="agent.avatar.pixel_check",
        area="Agent",
        label="头像像素尺寸校验（解压炸弹防护）",
        location="backend/app/services/agents/avatars.py",
        fix="pip install pillow 后重启（降级期间只按字节上限判断）",
        probe=_probe_pillow,
    ),
    Capability(
        id="artifact.workspace_image.resize",
        area="产物",
        label="工作区图片缩放",
        location="backend/app/services/artifacts/workspace_image.py",
        fix="pip install pillow 后重启（降级期间不缩放，超字节上限直接不放）",
        probe=_probe_pillow,
    ),
    Capability(
        id="artifact.fulltext_index",
        area="产物",
        label="产物内容全文索引（FTS5）",
        location="backend/app/services/artifacts/index.py",
        fix="换用带 FTS5 的 SQLite（官方 Python 发行版自带）后重启；期间子串召回照常",
        probe=_probe_artifact_fts,
    ),
    Capability(
        id="tools.browser",
        area="工具",
        label="浏览器自动化（browser.*）",
        location="backend/app/services/browser/tools.py",
        fix="pip install octop-browser 并设置 BROWSER_ENABLED=true",
        probe=_probe_browser,
    ),
    Capability(
        id="tools.web",
        area="工具",
        label="联网检索（web_search / web_fetch）",
        location="backend/app/services/tooling/web_tools.py",
        fix=(
            "web_fetch 默认可用（WEB_FETCH_ENABLED=false 可关）；"
            "web_search 需设置 WEB_SEARCH_PROVIDER（tavily / serper / bocha）"
            "与 WEB_SEARCH_API_KEY"
        ),
        probe=_probe_web,
    ),
    Capability(
        id="tools.git",
        area="工具",
        label="工作区仓库操作（git.*）",
        location="backend/app/services/git/repo.py",
        fix="在宿主机 / 镜像里安装 git 并确保在 PATH 中",
        probe=_probe_git,
    ),
    Capability(
        id="governance.secrets",
        area="治理",
        label="Secret 与渠道凭据加密存储",
        location="backend/app/services/governance/secrets.py",
        fix="设置 SECRETS_KEY（base64 的 32 字节）后重启",
        probe=_probe_secrets,
    ),
    Capability(
        id="identity.ldap",
        area="身份",
        label="LDAP 登录",
        location="backend/app/services/identity/ldap_auth.py",
        fix="pip install 'ldap3>=2.9' 并配置 LDAP_ENABLED / LDAP_URL / LDAP_USER_DN_TEMPLATE",
        probe=_probe_ldap,
    ),
    Capability(
        id="identity.oauth",
        area="身份",
        label="OAuth 授权码登录",
        location="backend/app/services/identity/oauth_login.py",
        fix="设置 OAUTH_LOGIN_ENABLED=true 并配齐 authorize / token / userinfo 三个端点与 client id、secret",
        probe=_probe_oauth,
    ),
    Capability(
        id="identity.oidc",
        area="身份",
        label="OIDC / JWT 登录",
        location="backend/app/core/oidc.py",
        fix="OIDC_ISSUER / OIDC_AUDIENCE / OIDC_JWKS_URL 三项必须同时配置（只配一部分会让 JWT 登录 401）",
        probe=_probe_oidc,
    ),
    Capability(
        id="observability.otlp",
        area="观测",
        label="OTLP trace / 指标导出",
        location="backend/app/core/telemetry.py",
        fix="pip install opentelemetry-exporter-otlp 并设置 OTEL_ENABLED=true、OTEL_EXPORTER_OTLP_ENDPOINT",
        probe=_probe_otlp,
    ),
)


def snapshot() -> dict:
    """当前所有登记能力的实时状态。

    单个探测抛异常时记 `unknown` 而不是让整张表 500——
    降级看板自己挂掉，是最没有说服力的故障。
    """
    items: list[dict] = []
    counts = {AVAILABLE: 0, DEGRADED: 0, DISABLED: 0, UNKNOWN: 0}

    for capability in CAPABILITIES:
        try:
            result = capability.probe()
        except Exception:  # noqa: BLE001 - 探测失败是报告的一部分
            logger.warning(
                "capability probe failed",
                exc_info=True,
                extra={"fields": {"capability": capability.id}},
            )
            result = ProbeResult(UNKNOWN, "探测失败（详见服务端日志）")

        counts[result.status] = counts.get(result.status, 0) + 1
        items.append(
            {
                "id": capability.id,
                "area": capability.area,
                "label": capability.label,
                "status": result.status,
                "reason": result.reason,
                "fix": capability.fix,
                "location": capability.location,
            }
        )

    return {
        "generated_at": now_utc(),
        "summary": {
            "total": len(items),
            "available": counts[AVAILABLE],
            "degraded": counts[DEGRADED],
            "disabled": counts[DISABLED],
            "unknown": counts[UNKNOWN],
        },
        "capabilities": items,
    }
