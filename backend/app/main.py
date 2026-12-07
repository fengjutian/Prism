import asyncio
import contextlib
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select

from app.api.error_handlers import register_exception_handlers
from app.api.middleware import RequestContextMiddleware
from app.api.router import register_routers
from app.core.config import settings
from app.core.logging import configure_logging
from app.core.telemetry import init_telemetry, shutdown_telemetry
from app.core.version import API_VERSION
from app.db.migrate import run_migrations
from app.db.session import SessionLocal
from app.models import entities  # noqa: F401  注册 SQLAlchemy 模型
from app.models.entities import Tenant
from app.services.agents.semantic_cache import sweep_loop as semantic_cache_sweep_loop
from app.services.audit.anchor import anchor_loop
from app.services.backup.scheduler import scheduler_loop as backup_scheduler_loop
from app.services.bridge.manager import get_bridge_manager
from app.services.browser.sessions import close_all as close_browser_sessions
from app.services.crawler import runner as crawler_runner
from app.services.execution.run_stream import get_run_hub
from app.services.execution.terminal_sessions import terminal_session_sweep_loop
from app.services.governance.approvals import approval_sweep_loop
from app.services.governance.retention import retention_loop
from app.services.identity.api_keys import ApiKeyService
from app.services.identity.password_auth import PasswordAuthService
from app.services.identity.tenants import bootstrap_default_tenant
from app.services.integrations.mcp_pool import get_mcp_pool
from app.services.knowledge_base.index_worker import index_worker_loop
from app.services.model_providers.download_jobs import model_download_worker_loop
from app.services.scheduling.scheduler import scheduler_loop
from app.services.skills_catalog.builtin_skills import ensure_builtin_capabilities
from app.services.tooling.tool_catalog import ensure_builtin_catalogs
from app.services.tooling.tool_offload import ensure_artifact_tools
from app.services.usage_reporting.quota import reclaim_loop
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
        if os.environ.get("OAOS_DESKTOP_MANAGED") == "1":
            db.commit()
            return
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
    if settings.crawler_enabled:
        try:
            recovered = crawler_runner.recover_interrupted()
            if recovered:
                logger.warning("已把 %s 个中断的爬虫任务标记为失败", recovered)
        except Exception:
            logger.warning("恢复中断的爬虫任务失败", exc_info=True)
    bootstrap_admin_key()
    # 用户名密码登录的引导管理员（配置了 BOOTSTRAP_ADMIN_PASSWORD 才创建）
    if settings.auth_enabled:
        with SessionLocal() as db:
            PasswordAuthService(db).ensure_bootstrap_admin()
    # 平台内建工具：artifact.read / artifact.list（取回、找回被旁路的大结果）。
    # 默认租户先注册一次；其它租户在首次调用时按需注册（见 tool_gateway）。
    with SessionLocal() as db:
        ensure_artifact_tools(db)
        db.commit()

    # 平台内置能力（office.exec 工具 + 内置技能，如 office-documents）。
    # 配了 EXECUTOR_OFFICE_IMAGE 才出现，默认不开（见 office_exec 模块说明）。
    # 逐个租户播种：内置能力是租户作用域的行，老租户也得补上，
    # 不能只播种默认租户。
    with SessionLocal() as db:
        for tenant_id in db.scalars(select(Tenant.id)).all():
            ensure_builtin_capabilities(db, tenant_id)
        db.commit()

    # 浏览器会话是**进程内**状态：每个 worker 会各自拉起一份 Chrome 并抢同一个
    # user-data-dir。多进程部署这里明确告警，别让它以「登录态时灵时不灵」的形式
    # 出现在运行期（见 docs/features/tools/browser-automation.md §11.4）。
    workers = int(os.environ.get("WEB_CONCURRENCY") or 1)
    if settings.browser_enabled and workers > 1:
        logger.warning(
            "浏览器会话是进程内状态，WEB_CONCURRENCY=%s 会让每个 worker 重复启动 Chrome",
            workers,
        )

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

    # 数据留存清理：按 retention_policies 删除到期数据。
    # 默认关闭（RETENTION_SWEEP_ENABLED）——它是不可逆删除，必须在配置好策略后再开。
    retention_task: asyncio.Task | None = None
    if settings.retention_sweep_enabled:
        retention_task = asyncio.create_task(retention_loop())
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

    # 实例互联：把库里标记为 connected 的出站连接重新拉起来（断线由守护任务退避重连）。
    # 默认关闭（BRIDGE_ENABLED）——它会**主动出站连外部地址**，不该在没配置时发生。
    if settings.bridge_enabled:
        with contextlib.suppress(Exception):
            await get_bridge_manager().restore()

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

    if retention_task is not None:
        retention_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await retention_task
    # 取消在途运行（避免留下半截任务），再回收 MCP 子进程
    await get_run_hub().close_all()
    await get_mcp_pool().close_all()
    # 实例互联：先断出站连接（不取消对端已经开始的运行），再收其他资源。
    with contextlib.suppress(Exception):
        await get_bridge_manager().stop_all()
    # 浏览器会话：Chrome 是我们拉起的子进程，停机不关就变成孤儿进程。
    await close_browser_sessions()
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
            expose_headers=["Content-Disposition"],
        )


app = CorsFastAPI(title=settings.app_name, version=API_VERSION, lifespan=lifespan)
app.add_middleware(RequestContextMiddleware)
register_exception_handlers(app)
# 路由装配在 `app/api/router.py`：那里同时记录了「谁必须先于谁注册」的原因。
register_routers(app)


@app.get("/health")
def health():
    return {"status": "ok", "version": API_VERSION}
