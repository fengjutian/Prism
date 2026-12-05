"""降级登记表：把「这台部署上哪些能力是降级的」变成一个可查的快照。

## 为什么要有它

降级散落在上传、OCR、头像、浏览器、密钥五个模块里，每处都只发一条日志。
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
from collections.abc import Callable
from dataclasses import dataclass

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
    return importlib.util.find_spec(name) is not None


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
    return ProbeResult(AVAILABLE, f"引擎：{provider.name}")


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
        id="tools.browser",
        area="工具",
        label="浏览器自动化（browser.*）",
        location="backend/app/services/browser/tools.py",
        fix="pip install octop-browser 并设置 BROWSER_ENABLED=true",
        probe=_probe_browser,
    ),
    Capability(
        id="governance.secrets",
        area="治理",
        label="Secret 与渠道凭据加密存储",
        location="backend/app/services/governance/secrets.py",
        fix="设置 SECRETS_KEY（base64 的 32 字节）后重启",
        probe=_probe_secrets,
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
