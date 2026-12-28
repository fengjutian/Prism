import asyncio
import contextlib
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import select

from app.core.config import settings
from app.core.logging import configure_logging
from app.core.telemetry import init_telemetry, shutdown_telemetry
from app.db.migrate import run_migrations
from app.db.session import SessionLocal
from app.db.sqlite_writer import start_sqlite_writer, stop_sqlite_writer
from app.evals.queue import evaluation_loop
from app.models import entities  # noqa: F401  注册 SQLAlchemy 模型
from app.models.entities import Tenant
from app.services.agents.collaboration.team_jobs import worker_loop
from app.services.agents.models.semantic_cache import sweep_loop as semantic_cache_sweep_loop
from app.services.agents.recovery.unattended import resume_loop
from app.services.audit.anchor import anchor_loop
from app.services.backup.scheduler import scheduler_loop as backup_scheduler_loop
from app.services.bridge.manager import get_bridge_manager
from app.services.browser.sessions import close_all as close_browser_sessions
from app.services.crawler import runner as crawler_runner
from app.services.execution.code_mode import shutdown_code_mode_pool
from app.services.execution.executor_jobs import executor_job_worker_loop
from app.services.execution.run_stream import get_run_hub
from app.services.execution.terminal_sessions import terminal_session_sweep_loop
from app.services.governance.approvals import approval_sweep_loop
from app.services.governance.retention import retention_loop
from app.services.identity.api_keys import ApiKeyService
from app.services.identity.password_auth import PasswordAuthService
from app.services.identity.tenants import bootstrap_default_tenant
from app.services.integrations.mcp_pool import get_mcp_pool
from app.services.knowledge_base.graph_worker import graph_worker_loop
from app.services.knowledge_base.index_worker import index_worker_loop
from app.services.media.video_jobs import media_job_worker_loop
from app.services.model_providers.download_jobs import model_download_worker_loop
from app.services.plugins.runtime import close_supervisor as close_plugin_supervisor
from app.services.proactive.service import proactive_loop
from app.services.scheduling.scheduler import scheduler_loop
from app.services.skills_catalog.builtin_skills import ensure_builtin_capabilities
from app.services.tooling.core.catalog import ensure_builtin_catalogs
from app.services.tooling.core.offload import ensure_artifact_tools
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
    if not settings.skip_migrations:
        run_migrations()
    start_sqlite_writer()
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

    if settings.run_stream_backend == "redis":
        try:
            await get_run_hub().start()
        except Exception:
            logger.warning(
                "run stream redis unavailable; falling back to in-process fanout",
                exc_info=True,
            )

    try:
        async with background_tasks(maintenance=settings.web_maintenance_enabled, sessions=True):
            # 实例互联：把库里标记为 connected 的出站连接重新拉起来（断线由守护任务退避重连）。
            # 默认关闭（BRIDGE_ENABLED）——它会**主动出站连外部地址**，不该在没配置时发生。
            if settings.bridge_enabled:
                with contextlib.suppress(Exception):
                    await get_bridge_manager().restore()
            yield
    finally:
        await shutdown_runtime()


async def shutdown_runtime() -> None:
    # 取消在途运行（避免留下半截任务），再回收 MCP 子进程
    await get_run_hub().close_all()
    await get_mcp_pool().close_all()
    # 实例互联：先断出站连接（不取消对端已经开始的运行），再收其他资源。
    with contextlib.suppress(Exception):
        await get_bridge_manager().stop_all()
    # 浏览器会话：Chrome 是我们拉起的子进程，停机不关就变成孤儿进程。
    await close_browser_sessions()
    # v3 插件长驻子进程：和浏览器会话同理，停机时要一起收掉。
    await close_plugin_supervisor()
    # Code Mode 的 Monty worker 池：同样是子进程，停机时一起收。
    await shutdown_code_mode_pool()
    await stop_sqlite_writer()
    shutdown_telemetry()


@asynccontextmanager
async def background_tasks(*, maintenance: bool, sessions: bool = False):
    tasks: list[asyncio.Task] = []
    try:
        if maintenance:
            tasks.append(asyncio.create_task(evaluation_loop(), name="evaluation_loop"))
        if maintenance and settings.cron_enabled:
            tasks.append(asyncio.create_task(scheduler_loop(), name="scheduler_loop"))
        if maintenance and settings.knowledge_index_enabled:
            tasks.append(asyncio.create_task(index_worker_loop(), name="index_worker_loop"))
        if maintenance and settings.knowledge_graph_enabled:
            tasks.append(asyncio.create_task(graph_worker_loop(), name="graph_worker_loop"))
        if maintenance and settings.quota_enabled and settings.quota_reclaim_enabled:
            tasks.append(asyncio.create_task(reclaim_loop(), name="reclaim_loop"))
        if maintenance and settings.audit_anchor_enabled and settings.audit_anchor_backend != "none":
            tasks.append(asyncio.create_task(anchor_loop(), name="anchor_loop"))
        if maintenance and settings.approval_sweep_enabled and settings.approval_ttl_seconds > 0:
            tasks.append(asyncio.create_task(approval_sweep_loop(), name="approval_sweep_loop"))
        if maintenance and settings.semantic_cache_sweep_enabled:
            tasks.append(asyncio.create_task(semantic_cache_sweep_loop(), name="semantic_cache_sweep_loop"))
        if maintenance and settings.workflow_delay_sweep_enabled:
            tasks.append(asyncio.create_task(workflow_maintenance_loop(), name="workflow_maintenance_loop"))
        if maintenance and settings.backup_schedule_enabled:
            tasks.append(asyncio.create_task(backup_scheduler_loop(), name="backup_scheduler_loop"))
        if maintenance and (settings.retention_sweep_enabled or settings.network_event_retention_days > 0):
            tasks.append(asyncio.create_task(retention_loop(), name="retention_loop"))
        if maintenance and settings.model_download_worker_enabled:
            tasks.append(asyncio.create_task(model_download_worker_loop(), name="model_download_worker_loop"))
        if maintenance and settings.executor_job_worker_enabled:
            tasks.append(asyncio.create_task(executor_job_worker_loop(), name="executor_job_worker_loop"))
        if maintenance:
            tasks.append(asyncio.create_task(worker_loop(), name="team_queue"))
            tasks.append(asyncio.create_task(proactive_loop(), name="proactive_loop"))
        if (
            maintenance
            and bool(getattr(settings, "media_video_base_url", ""))
            and bool(getattr(settings, "media_video_api_key", ""))
        ):
            tasks.append(asyncio.create_task(media_job_worker_loop(), name="media_job_worker_loop"))
        if sessions:
            tasks.append(asyncio.create_task(resume_loop(), name="chat_recovery"))
        if sessions and settings.terminal_sessions_enabled:
            tasks.append(asyncio.create_task(terminal_session_sweep_loop(), name="terminal_session_sweep_loop"))
        yield
    finally:
        for task in tasks:
            task.cancel()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for task, result in zip(tasks, results, strict=True):
            if isinstance(result, Exception):
                logger.error("Background task failed: %s", task.get_name(), exc_info=result)
