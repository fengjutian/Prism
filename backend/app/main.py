import asyncio
import contextlib
import importlib.util
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select

from app.api.abac_routes import router as abac_router
from app.api.admin_routes import router as admin_router
from app.api.agent_release_routes import router as agent_release_router
from app.api.agent_template_routes import router as agent_template_router
from app.api.agent_version_routes import router as agent_version_router
from app.api.approval_flow_routes import router as approval_flow_router
from app.api.approval_routes import router as approval_router
from app.api.auth_routes import router as auth_router
from app.api.avatar_routes import router as avatar_router
from app.api.avatar_upload import router as avatar_upload_router
from app.api.avatar_upload import unavailable_router as avatar_upload_unavailable
from app.api.backup_routes import router as backup_router
from app.api.channel_admin_routes import router as channel_admin_router
from app.api.channel_routes import router as channel_router
from app.api.channel_webhook_routes import router as channel_webhook_router
from app.api.conversation_version_routes import router as conversation_version_router
from app.api.cron_routes import router as cron_router
from app.api.error_handlers import register_exception_handlers
from app.api.gateway_routes import router as gateway_router
from app.api.git_routes import router as git_router
from app.api.governance_routes import router as governance_router
from app.api.terminal_routes import router as terminal_router
from app.api.expert_market_routes import router as expert_market_router
from app.api.impersonation_routes import router as impersonation_router
from app.api.invitation_routes import router as invitation_router
from app.api.knowledge_routes import router as knowledge_router
from app.api.knowledge_upload import router as knowledge_upload_router
from app.api.knowledge_upload import unavailable_router as knowledge_upload_unavailable
from app.api.mcp_market_upload import router as mcp_market_upload_router
from app.api.mcp_market_upload import unavailable_router as mcp_market_upload_unavailable
from app.api.mcp_routes import router as mcp_router
from app.api.memory_routes import router as memory_router
from app.api.middleware import RequestContextMiddleware
from app.api.model_routes import router as model_router
from app.api.model_download_routes import router as model_download_router
from app.api.oauth_routes import router as oauth_router
from app.api.persona_routes import router as persona_router
from app.api.plugin_market_routes import router as plugin_market_router
from app.api.plugin_market_upload import router as plugin_market_upload_router
from app.api.plugin_market_upload import unavailable_router as plugin_market_upload_unavailable
from app.api.preference_routes import router as preference_router
from app.api.profile_routes import router as profile_router
from app.api.routes import router
from app.api.run_routes import router as run_router
from app.api.runtime_settings_routes import router as runtime_settings_router
from app.api.search_routes import router as search_router
from app.api.secret_routes import router as secret_router
from app.api.setup_routes import router as setup_router
from app.api.skill_package_routes import router as skill_package_router
from app.api.skill_package_upload import router as skill_package_upload_router
from app.api.skill_package_upload import unavailable_router as skill_package_upload_unavailable
from app.api.skill_routes import router as skill_router
from app.api.slash_routes import router as slash_router
from app.api.team_routes import router as team_router
from app.api.tenant_routes import router as tenant_router
from app.api.tool_routes import router as tool_router
from app.api.tool_catalog_routes import router as tool_catalog_router
from app.api.usage_routes import router as usage_router
from app.api.version_routes import router as version_router
from app.api.workflow_routes import router as workflow_router
from app.api.ws_routes import router as ws_router
from app.core.config import settings
from app.core.logging import configure_logging
from app.core.telemetry import init_telemetry, shutdown_telemetry
from app.core.version import API_VERSION
from app.db.migrate import run_migrations
from app.db.session import SessionLocal
from app.models import entities  # noqa: F401  注册 SQLAlchemy 模型
from app.models.entities import Tenant
from app.services.api_keys import ApiKeyService
from app.services.approvals import approval_sweep_loop
from app.services.audit_anchor import anchor_loop
from app.services.backup_scheduler import scheduler_loop as backup_scheduler_loop
from app.services.builtin_skills import ensure_builtin_capabilities
from app.services.cron_scheduler import scheduler_loop
from app.services.knowledge_base.index_worker import index_worker_loop
from app.services.model_providers.download_jobs import model_download_worker_loop
from app.services.mcp_pool import get_mcp_pool
from app.services.password_auth import PasswordAuthService
from app.services.quota import reclaim_loop
from app.services.run_stream import get_run_hub
from app.services.semantic_cache import sweep_loop as semantic_cache_sweep_loop
from app.services.tenants import bootstrap_default_tenant
from app.services.terminal_sessions import terminal_session_sweep_loop
from app.services.tooling.tool_offload import ensure_artifact_read_tool
from app.services.tooling.tool_catalog import ensure_builtin_catalogs
from app.workflows.graph import maintenance_loop as workflow_maintenance_loop

logger = logging.getLogger(__name__)


def bootstrap_admin_key() -> None:
    """确保系统里至少有一个可用的 admin 密钥。

    没有配置 BOOTSTRAP_ADMIN_API_KEY 时自动生成一把，并在日志里打印一次——
    这是「首次启动即可用」与「默认开启认证」之间的折中，务必只在可信环境查看日志。
    """
    if not settings.auth_enabled:
        logger.warning(
            "AUTH_ENABLED=false：所有接口无需认证即可访问，且具备管理员权限",
            extra={"fields": {"warning": "insecure_mode"}},
        )
        return

    with SessionLocal() as db:
        # 先确保默认租户存在，否则引导密钥会因为租户校验失败
        bootstrap_default_tenant(db)
        raw = ApiKeyService(db).ensure_bootstrap_admin(settings.bootstrap_admin_api_key)

    if raw:
        logger.warning(
            "已生成初始 admin API Key（仅显示这一次，请立即保存）",
            extra={
                "fields": {
                    "api_key": raw,
                    "hint": "建议复制到 backend/.env 的 BOOTSTRAP_ADMIN_API_KEY",
                }
            },
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging(settings.log_level)
    # 默认关闭；配置 OTEL_ENABLED 后才会真正建立 provider
    init_telemetry()
    # 原先是 Base.metadata.create_all；现在 schema 由 Alembic 迁移唯一负责。
    run_migrations()
    bootstrap_admin_key()
    # 用户名密码登录的引导管理员（配置了 BOOTSTRAP_ADMIN_PASSWORD 才创建）
    if settings.auth_enabled:
        with SessionLocal() as db:
            PasswordAuthService(db).ensure_bootstrap_admin()
    # 平台内建工具：artifact.read（取回被旁路的大结果）。
    # 默认租户先注册一次；其它租户在首次调用时按需注册（见 tool_gateway）。
    with SessionLocal() as db:
        ensure_artifact_read_tool(db)
        db.commit()

    # 平台内置能力（office.exec 工具 + 内置技能，如 office-documents）。
    # 配了 EXECUTOR_OFFICE_IMAGE 才出现，默认不开（见 office_exec 模块说明）。
    # 逐个租户播种：内置能力是租户作用域的行，老租户也得补上，
    # 不能只播种默认租户。
    with SessionLocal() as db:
        for tenant_id in db.scalars(select(Tenant.id)).all():
            ensure_builtin_capabilities(db, tenant_id)
        db.commit()

    # 出厂工具目录（研发 / 数据 / 办公 / 通用）：随代码发布，首次启动时播种。
    # 播种只挑注册表里此刻存在的工具名，某个内建工具下线也不会让启动失败。
    if settings.tool_catalog_enabled:
        with SessionLocal() as db:
            for tenant_id in db.scalars(select(Tenant.id)).all():
                ensure_builtin_catalogs(db, tenant_id)
            db.commit()

    # 定时任务调度：进程内轮询。多实例部署需要外部分布式锁，这里不假装支持。
    scheduler_task: asyncio.Task | None = None
    if settings.cron_enabled:
        scheduler_task = asyncio.create_task(scheduler_loop())

    # 知识库索引 worker：处理文件上传后排队的解析/OCR/切块任务。
    # 每个数据库只启用一个索引 worker，以便启动时恢复中断的任务。
    index_task: asyncio.Task | None = None
    if settings.knowledge_index_enabled:
        index_task = asyncio.create_task(index_worker_loop())

    # 配额回收：释放过期未结算的预留。进程崩了的时候预留没人结算，
    # 额度会被永久占住——这条循环是那道保险。
    quota_task: asyncio.Task | None = None
    if settings.quota_enabled and settings.quota_reclaim_enabled:
        quota_task = asyncio.create_task(reclaim_loop())

    # 审计链头外部锚定：默认关闭，配 AUDIT_ANCHOR_ENABLED=true 才启动。
    anchor_task: asyncio.Task | None = None
    if settings.audit_anchor_enabled and settings.audit_anchor_backend != "none":
        anchor_task = asyncio.create_task(anchor_loop())

    # 审批超时：待审批过了 TTL 自动拒绝并终止运行。
    approval_task: asyncio.Task | None = None
    if settings.approval_sweep_enabled and settings.approval_ttl_seconds > 0:
        approval_task = asyncio.create_task(approval_sweep_loop())

    # 语义缓存过期回收：默认开启，但只有总开关打开时才真正写缓存。
    cache_task: asyncio.Task | None = None
    if settings.semantic_cache_sweep_enabled:
        cache_task = asyncio.create_task(semantic_cache_sweep_loop())

    # 工作流 delay / 子流程唤醒：有挂起执行时才会写库。
    workflow_task: asyncio.Task | None = None
    if settings.workflow_delay_sweep_enabled:
        workflow_task = asyncio.create_task(workflow_maintenance_loop())

    # 自动备份调度：按 cron 表达式把备份写到 StorageBackend。
    # 默认关闭（BACKUP_SCHEDULE_ENABLED）——它会**主动写外部介质**，
    # 不该在没配置时隐式发生。多实例部署同样需要外部锁，这里不假装支持。
    backup_task: asyncio.Task | None = None
    if settings.backup_schedule_enabled:
        backup_task = asyncio.create_task(backup_scheduler_loop())

    # 本地模型下载任务（Ollama / ONNX）的轮询 worker。
    # 默认关闭——它会**主动往外部拉模型**，不该在没配置时隐式发生。
    model_download_task: asyncio.Task | None = None
    if settings.model_download_worker_enabled:
        model_download_task = asyncio.create_task(model_download_worker_loop())

    # 终端会话回收：会话是进程内状态，过期后要删掉它的工作区目录。
    # 默认关闭（TERMINAL_SESSIONS_ENABLED）——没开会话时没有可回收的东西。
    terminal_session_task: asyncio.Task | None = None
    if settings.terminal_sessions_enabled:
        terminal_session_task = asyncio.create_task(terminal_session_sweep_loop())

    yield

    if scheduler_task is not None:
        scheduler_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await scheduler_task

    if index_task is not None:
        index_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await index_task

    if quota_task is not None:
        quota_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await quota_task

    if anchor_task is not None:
        anchor_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await anchor_task

    if approval_task is not None:
        approval_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await approval_task

    if cache_task is not None:
        cache_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await cache_task

    if workflow_task is not None:
        workflow_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await workflow_task

    if backup_task is not None:
        backup_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await backup_task

    if model_download_task is not None:
        model_download_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await model_download_task

    if terminal_session_task is not None:
        terminal_session_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await terminal_session_task

    # 取消在途运行（避免留下半截任务），再回收 MCP 子进程
    await get_run_hub().close_all()
    await get_mcp_pool().close_all()
    shutdown_telemetry()


class CorsFastAPI(FastAPI):
    def build_middleware_stack(self):
        # Include responses generated by Starlette's outer server error handler.
        return CORSMiddleware(
            super().build_middleware_stack(),
            allow_origins=settings.cors_origin_list,
            allow_origin_regex=settings.cors_origin_regex or None,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )


app = CorsFastAPI(title=settings.app_name, version=API_VERSION, lifespan=lifespan)
app.add_middleware(RequestContextMiddleware)
register_exception_handlers(app)
app.include_router(router)
# 插件市场必须排在 tool_router **前面**：FastAPI 按注册顺序匹配路由，
# 否则 /tools/plugins/market 会被 /tools/{tool_id} 抢先接走。
app.include_router(plugin_market_router)
# MCP 服务器管理同样排在 tool_router 前面：更具体的路径要先注册，
# 否则 /mcp/servers/{name}/install 这类路径会被 tool_router 的
# /mcp/servers/{server_name}/sync 抢先接走。
app.include_router(mcp_router)
app.include_router(tool_router)
app.include_router(tool_catalog_router)
app.include_router(auth_router)
# 首启向导：这两个端点**免认证**（首启时系统里还没有凭据），
# 鉴权由端点自己严格条件化（见 api/setup_routes.py 的模块说明）。
app.include_router(setup_router)
app.include_router(run_router)
app.include_router(skill_router)
app.include_router(skill_package_router)
app.include_router(agent_version_router)
app.include_router(agent_release_router)
app.include_router(agent_template_router)
app.include_router(secret_router)
app.include_router(team_router)
app.include_router(workflow_router)
app.include_router(governance_router)
app.include_router(slash_router)
app.include_router(invitation_router)
app.include_router(impersonation_router)
app.include_router(expert_market_router)
app.include_router(terminal_router)
app.include_router(tenant_router)
app.include_router(persona_router)
app.include_router(oauth_router)
app.include_router(preference_router)
app.include_router(admin_router)
app.include_router(abac_router)
app.include_router(conversation_version_router)
app.include_router(cron_router)
app.include_router(approval_router)
app.include_router(approval_flow_router)
app.include_router(memory_router)
app.include_router(knowledge_router)
app.include_router(runtime_settings_router)
# 上传依赖 python-multipart：缺失时只降级这一个端点，而不是让整个应用起不来
if importlib.util.find_spec("multipart") is not None:
    app.include_router(knowledge_upload_router)
else:
    logger.warning(
        "python-multipart 未安装：文件上传端点降级为 501（pip install -r requirements.txt 修复）",
        extra={"fields": {"feature": "knowledge_upload"}},
    )
    app.include_router(knowledge_upload_unavailable)
# 技能包上传同样依赖 python-multipart
if importlib.util.find_spec("multipart") is not None:
    app.include_router(skill_package_upload_router)
else:
    logger.warning(
        "python-multipart 未安装：技能包上传端点降级为 501（pip install -r requirements.txt 修复）",
        extra={"fields": {"feature": "skill_package_upload"}},
    )
    app.include_router(skill_package_upload_unavailable)
# 插件包上传同样依赖 python-multipart
if importlib.util.find_spec("multipart") is not None:
    app.include_router(plugin_market_upload_router)
else:
    logger.warning(
        "python-multipart 未安装：插件包上传端点降级为 501（pip install -r requirements.txt 修复）",
        extra={"fields": {"feature": "plugin_market_upload"}},
    )
    app.include_router(plugin_market_upload_unavailable)
# MCP 服务器包上传同样依赖 python-multipart
if importlib.util.find_spec("multipart") is not None:
    app.include_router(mcp_market_upload_router)
else:
    logger.warning(
        "python-multipart 未安装：MCP 服务器包上传端点降级为 501（pip install -r requirements.txt 修复）",
        extra={"fields": {"feature": "mcp_market_upload"}},
    )
    app.include_router(mcp_market_upload_unavailable)
app.include_router(avatar_router)
app.include_router(profile_router)
# 头像上传依赖 python-multipart：缺失时只降级这个端点
if importlib.util.find_spec("multipart") is not None:
    app.include_router(avatar_upload_router)
else:
    logger.warning(
        "python-multipart 未安装：头像上传端点降级为 501（pip install -r requirements.txt 修复）",
        extra={"fields": {"feature": "avatar_upload"}},
    )
    app.include_router(avatar_upload_unavailable)
app.include_router(usage_router)
app.include_router(gateway_router)
app.include_router(git_router)
app.include_router(search_router)
app.include_router(model_router)
app.include_router(model_download_router)
app.include_router(backup_router)
# WebSocket 网关：关闭时（WS_ENABLED=false）端点会直接 close(1008)，
# 不影响 HTTP 路由。WS 路由不进 OpenAPI。
app.include_router(ws_router)
app.include_router(channel_admin_router)
app.include_router(channel_webhook_router)
app.include_router(channel_router)
app.include_router(version_router)


@app.get("/health")
def health():
    return {"status": "ok", "version": API_VERSION}
