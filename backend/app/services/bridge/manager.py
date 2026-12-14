"""连接管理器：谁在连、断了怎么重连、业务请求往哪条连接上发。

进程级单例（`get_bridge_manager()`）。它持有的是**运行时状态**，
配置与凭据在数据库里（`bridge_connections`），两者不混。

重连策略：读循环一结束就退避重连（1s → 2s → … → BRIDGE_RECONNECT_MAX_SECONDS），
不做「无限快速重试」——对端重启时那样只会把它按在地上。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import BridgeConnection
from app.services.bridge import service
from app.services.bridge.client import BridgeClient, BridgeError, StreamHandle

logger = logging.getLogger(__name__)


class BridgeManager:
    def __init__(self) -> None:
        self._clients: dict[str, BridgeClient] = {}
        # connection_id → tenant_id：后台任务没有请求上下文，落库时必须自己声明租户。
        self._tenants: dict[str, str] = {}
        self._supervisors: dict[str, asyncio.Task] = {}
        self._stopping = False

    # ------------------------------------------------------------------
    # 启停
    # ------------------------------------------------------------------

    async def start_connection(self, record: BridgeConnection, token: str) -> BridgeClient:
        """建连并把重连守护挂上。失败抛 `BridgeError`（调用方翻译成 HTTP）。"""
        if not settings.bridge_enabled:
            raise BridgeError("实例互联未开启")
        await self.stop_connection(record.connection_id, update_status=False)
        client = BridgeClient(
            connection_id=record.connection_id,
            base_url=record.peer_base_url,
            token=token,
        )
        await client.connect()
        self._clients[record.connection_id] = client
        self._tenants[record.connection_id] = record.tenant_id
        self._supervisors[record.connection_id] = asyncio.create_task(self._supervise(record.connection_id))
        self._mark(
            record.tenant_id,
            record.connection_id,
            status=service.STATUS_CONNECTED,
            peer_instance_id=client.peer_instance_id,
        )
        return client

    async def stop_connection(self, connection_id: str, *, update_status: bool = True) -> None:
        client = self._clients.pop(connection_id, None)
        tenant_id = self._tenants.pop(connection_id, None)
        supervisor = self._supervisors.pop(connection_id, None)
        if supervisor is not None:
            supervisor.cancel()
            with contextlib.suppress(BaseException):
                await supervisor
        if client is not None:
            await client.close()
        if update_status and tenant_id:
            self._mark(tenant_id, connection_id, status=service.STATUS_DISCONNECTED)

    async def stop_all(self) -> None:
        self._stopping = True
        for connection_id in list(self._clients):
            await self.stop_connection(connection_id, update_status=False)
        self._stopping = False

    async def restore(self) -> None:
        """启动时把库里标记为 connected/connecting 的出站连接重新拉起来。

        **只恢复出站**：入站连接的「连接」属于对端，本进程重启后等对端重连即可。
        """
        if not settings.bridge_enabled:
            return
        with SessionLocal() as db:
            token = set_tenant(None)
            try:
                records = service.list_connections(db, direction=service.DIRECTION_OUTBOUND)
            finally:
                reset_tenant(token)
        for record in records:
            if record.status not in {service.STATUS_CONNECTED, service.STATUS_CONNECTING}:
                continue
            try:
                with SessionLocal() as db:
                    token = set_tenant(record.tenant_id)
                    try:
                        fresh = db.get(BridgeConnection, record.id)
                        if fresh is None:
                            continue
                        secret = service.peer_secret(fresh)
                    finally:
                        reset_tenant(token)
                await self.start_connection(record, secret)
            except Exception:
                logger.warning("bridge restore failed for %s", record.connection_id, exc_info=True)
                self._mark(
                    record.tenant_id, record.connection_id, status=service.STATUS_ERROR, error="启动恢复失败"
                )

    # ------------------------------------------------------------------
    # 运行时
    # ------------------------------------------------------------------

    def client_for(self, connection_id: str) -> BridgeClient:
        client = self._clients.get(connection_id)
        if client is None:
            raise AppError(ErrorCode.BRIDGE_UNAVAILABLE, "连接未建立或已断开，请先测试连接", status_code=503)
        return client

    async def request(
        self, connection_id: str, method: str, path: str, **kwargs: Any
    ) -> tuple[int, dict[str, str], bytes]:
        return await self.client_for(connection_id).request(method, path, **kwargs)

    async def open_stream(self, connection_id: str, method: str, path: str, **kwargs: Any) -> StreamHandle:
        return await self.client_for(connection_id).open_stream(method, path, **kwargs)

    def is_connected(self, connection_id: str) -> bool:
        return connection_id in self._clients

    def latency_ms(self, connection_id: str) -> int | None:
        client = self._clients.get(connection_id)
        return getattr(client, "latency_ms", None)

    # ------------------------------------------------------------------
    # 重连守护
    # ------------------------------------------------------------------

    async def _supervise(self, connection_id: str) -> None:
        backoff = 1.0
        max_backoff = max(1.0, float(settings.bridge_reconnect_max_seconds))
        while not self._stopping:
            client = self._clients.get(connection_id)
            tenant_id = self._tenants.get(connection_id)
            if client is None or tenant_id is None:
                return
            # 读循环结束 = 连接失效。
            reader = client._reader  # noqa: SLF001 - 同一个包内的生命周期协作
            if reader is not None:
                with contextlib.suppress(BaseException):
                    await reader
            self._clients.pop(connection_id, None)
            self._mark(tenant_id, connection_id, status=service.STATUS_DISCONNECTED)
            if self._stopping:
                return
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, max_backoff)
            if self._stopping:
                return
            try:
                secret, base_url = self._load_secret(tenant_id, connection_id)
            except Exception:
                logger.info("bridge connection vanished: %s", connection_id)
                return
            new_client = BridgeClient(connection_id=connection_id, base_url=base_url, token=secret)
            try:
                await new_client.connect()
            except Exception as exc:
                logger.info("bridge reconnect failed (%s): %s", connection_id, exc)
                self._mark(tenant_id, connection_id, status=service.STATUS_ERROR, error=str(exc))
                continue
            self._clients[connection_id] = new_client
            backoff = 1.0
            self._mark(
                tenant_id,
                connection_id,
                status=service.STATUS_CONNECTED,
                peer_instance_id=new_client.peer_instance_id,
            )

    # ------------------------------------------------------------------
    # 落库助手（后台任务没有请求上下文，必须自己声明租户）
    # ------------------------------------------------------------------

    def _load_secret(self, tenant_id: str, connection_id: str) -> tuple[str, str]:
        with SessionLocal() as db:
            token = set_tenant(tenant_id)
            try:
                record = service.get_by_connection_id(db, connection_id)
                if record is None or record.direction != service.DIRECTION_OUTBOUND:
                    raise LookupError("connection not found")
                return service.peer_secret(record), record.peer_base_url
            finally:
                reset_tenant(token)

    def _mark(self, tenant_id: str, connection_id: str, **kwargs: Any) -> None:
        with SessionLocal() as db:
            token = set_tenant(tenant_id)
            try:
                record = service.get_by_connection_id(db, connection_id)
                if record is not None:
                    service.mark_status(db, record, **kwargs)
            except Exception:
                logger.warning("bridge status update failed", exc_info=True)
            finally:
                reset_tenant(token)


_manager: BridgeManager | None = None


def get_bridge_manager() -> BridgeManager:
    global _manager
    if _manager is None:
        _manager = BridgeManager()
    return _manager


def reset_bridge_manager() -> None:
    """测试用：丢掉进程单例（避免用例之间互相看到对方的连接）。"""
    global _manager
    _manager = None
