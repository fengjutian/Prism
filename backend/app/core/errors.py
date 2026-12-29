"""业务错误类型与稳定的错误码。

原则：对外只暴露机器可读的 code 和安全的 message，不把上游原始错误体、
堆栈或配置细节回显给调用方；细节只进日志。
"""

from __future__ import annotations

from typing import Any

from app.core.i18n import translate


class ErrorCode:
    """对外契约中的错误码（客户端可按它分支，不要按 message 文案分支）。"""

    NOT_FOUND = "not_found"
    VALIDATION_ERROR = "validation_error"
    CONFLICT = "conflict"
    UNAUTHORIZED = "unauthorized"
    FORBIDDEN = "forbidden"
    RATE_LIMITED = "rate_limited"
    QUOTA_EXCEEDED = "quota_exceeded"
    MODEL_NOT_CONFIGURED = "model_not_configured"
    MODEL_PROVIDER_ERROR = "model_provider_error"
    MODEL_TIMEOUT = "model_timeout"
    # 所有候选上游都不可用（熔断全开 / 全部失败）。与 502 区分开：
    # 502 是「上游报错了」，503 是「现在没有可用的上游」，客户端该做的是稍后再试。
    MODEL_UNAVAILABLE = "model_unavailable"
    INTERNAL_ERROR = "internal_error"

    # ---- V0.2 工具层 ----
    TOOL_NOT_FOUND = "tool_not_found"
    TOOL_DISABLED = "tool_disabled"
    TOOL_NOT_BOUND = "tool_not_bound"
    DEPENDENCY_MISSING = "dependency_missing"
    TOOL_NOT_OFFERED = "tool_not_offered"
    TOOL_ARGUMENTS_INVALID = "tool_arguments_invalid"
    POLICY_DENIED = "policy_denied"
    TOOL_EXECUTION_FAILED = "tool_execution_failed"
    TOOL_TIMEOUT = "tool_timeout"
    EXECUTOR_NOT_AVAILABLE = "executor_not_available"
    MCP_ERROR = "mcp_error"

    # ---- V0.3 隔离执行器 ----
    EXECUTOR_ERROR = "executor_error"
    ARTIFACT_NOT_FOUND = "artifact_not_found"

    # ---- 插件化工具协议 ----
    PLUGIN_ERROR = "plugin_error"

    # ---- 内容审核（V1.2）----
    GUARDRAIL_BLOCKED = "guardrail_blocked"

    # ---- V0.4 发布与凭据 ----
    # Agent 未授权使用某个 secret，或该 secret 不存在（刻意不区分，避免探测）
    SECRET_FORBIDDEN = "secret_forbidden"

    # ---- 多渠道网关 ----
    # 平台拒绝发送/推送（凭据失效、用户不在可见范围等）；与内部 5xx 区分
    CHANNEL_DELIVERY_FAILED = "channel_delivery_failed"

    # ---- 实例互联 Bridge ----
    # 连接未建立/已断开（503）：客户端该做的是先测试连接或稍后再试
    BRIDGE_UNAVAILABLE = "bridge_unavailable"
    # 隧道请求不在能力白名单内（403，刻意不解释细节）
    BRIDGE_TUNNEL_DENIED = "bridge_tunnel_denied"


class AppError(Exception):
    """可安全返回给客户端业务错误。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        details: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        # 面向用户的文案按当前请求的语言翻译；查不到就原样返回中文。
        # **这是服务端 i18n 的唯一落点**：80 多个文件里的几百处 AppError
        # 一处都不用改，翻译集中在这里发生（见 docs/features/operations/server-i18n.md）。
        # code 保持不变——客户端按 code 分支的契约不能破。
        localized = translate(message)
        super().__init__(localized)
        self.code = code
        self.message = localized
        self.status_code = status_code
        self.details = details
        # 例如 429 的 Retry-After
        self.headers = headers
