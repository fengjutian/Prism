import logging
from functools import partial
from importlib import import_module
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.authority_manifest import AuthorityEntry
from app.core.integration_config import (
    ConnectorOAuthClient as ConnectorOAuthClient,
)
from app.core.integration_config import (
    FallbackConfig as FallbackConfig,
)
from app.core.integration_config import (
    McpServerConfig as McpServerConfig,
)
from app.core.integration_config import (
    ProviderConfig as ProviderConfig,
)
from app.core.integration_config import (
    RouteConfig as RouteConfig,
)
from app.core.model_capabilities import ModelCapabilities
from app.core.model_governance import ModelGovernancePolicy
from app.core.runtime_paths import default_database_url

_load_runtime_config = partial(import_module, "app.core.runtime_config")

# system prompt 之外至少要给历史消息留的字符数（上下文预算里剩下的部分）。
SYSTEM_PROMPT_CONTEXT_RESERVE = 16000
# system prompt 上限的下限：不管预算多小都不低于这个值——
# 上限往下掉会让已经存进去的 prompt 变成「改不动的坏数据」。
SYSTEM_PROMPT_MIN_CHARS = 20000


def system_prompt_limit_for(context_max_chars: int, agent_max: int) -> int:
    """system prompt 的实际字符上限（**唯一事实源**）。

    上限 = min(显式配置, 上下文预算里能给 prompt 的部分)，
    但**不低于 SYSTEM_PROMPT_MIN_CHARS**：否则运维把上下文预算调小之后，
    已经存进去的 prompt 会突然「改不动」（超限的 Agent 连编辑都 422）——
    那是改配置改出来的坏数据。

    单独抽成模块级函数：租户级运行时配置会**分别**覆盖
    `context_max_chars` 与 `agent_system_prompt_max_chars`，
    派生值必须按「两个被覆盖后的值」重新算，不能读 `Settings` 上的属性。
    """
    room = max(context_max_chars - SYSTEM_PROMPT_CONTEXT_RESERVE, SYSTEM_PROMPT_MIN_CHARS)
    return min(agent_max, room)


class GroundingPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    second_model: str | None = Field(default=None, min_length=1)
    cross_check_from: int = Field(default=2, ge=0, le=4)
    allow_rewrite: bool = True


class Settings(BaseSettings):
    app_name: str = "Enterprise Agent Platform"
    database_url: str = Field(default_factory=default_database_url)
    # 私有化部署：由 Helm pre-upgrade Job 执行迁移时，应用 Pod 跳过启动迁移。
    skip_migrations: bool = False
    # 连接池（仅对非 SQLite 生效，见 db/session.py）。
    #
    # 以前这些值全部依赖 SQLAlchemy 的隐式默认（pool_size=5、max_overflow=10、
    # pool_timeout=30）。同步端点跑在 AnyIO 的 40 个线程里，于是第 16 个并发
    # DB 操作就开始排队、并在 30 秒后抛 QueuePool 超时——现象是「接口偶发卡死」，
    # 而不是明确的连接耗尽错误。显式写出来，至少让它可观测、可调。
    #
    # 容量按上限而不是按池子给：pool_size + max_overflow 应 >= 线程数（40），
    # 但别超过数据库端 max_connections 的余量（MySQL 8.0 默认 151，
    # 要留给迁移、备份与运维会话）。
    db_pool_size: int = 20
    db_max_overflow: int = 20
    # 拿不到连接时等多久。默认 30 秒太长：它会把「池子不够」伪装成「慢接口」。
    db_pool_timeout: float = 10.0
    # 连接回收。MySQL 服务端 wait_timeout 默认 8 小时，池里的连接可能先被掐掉；
    # pool_pre_ping 能兜住，但提前回收更省一次失败重试。
    db_pool_recycle: int = 1800
    # 5173 and 5174 are the web and desktop Vite dev ports; Tauri origins are used by the packaged
    # desktop client (Windows uses http://tauri.localhost, macOS/Linux use the
    # custom tauri:// scheme).
    cors_origins: str = (
        "http://localhost:5173,"
        "http://127.0.0.1:5173,"
        "http://localhost:5174,"
        "http://127.0.0.1:5174,"
        "http://tauri.localhost,"
        "https://tauri.localhost,"
        "tauri://localhost"
    )
    # 本地开发常用任意端口/主机名（localhost 与 127.0.0.1）。
    # 生产部署请用 CORS_ORIGINS 明确列出来源。
    cors_origin_regex: str = r"https?://(localhost|127\.0\.0\.1)(:\d+)?"
    model_provider: str = "openai_compatible"
    model_base_url: str = "https://api.openai.com/v1"
    model_api_key: str = ""
    # 创建 Agent 时未显式指定 model 的默认模型（原先该配置从未被使用）。
    model_name: str = "gpt-4o-mini"
    # Tenant -> base model -> phase -> exact registered model alias.
    execution_model_routes: dict[str, dict[str, dict[str, str]]] = Field(default_factory=dict)
    auto_acceptance: bool = True
    screenshot_channel_tolerance: int = Field(default=8, ge=0, le=32)
    screenshot_changed_limit: float = Field(default=0.01, ge=0, le=0.1)
    screenshot_dynamic_limit: float = Field(default=0.1, ge=0, le=0.2)
    model_capabilities: dict[str, ModelCapabilities] = Field(default_factory=dict)

    # 单次请求可装入上下文的字符预算，超出则丢弃最旧的历史消息。
    # 64000：system prompt 放宽到 48000 之后，得给历史消息留够位置，
    # 否则 prompt 一写长，历史就被裁没了（裁剪只丢历史，system 永远保留）。
    context_max_chars: int = 64000
    # Agent system prompt 的字符上限（可运维配置）。
    # **运行时动态校验**：DTO、模板截断、前端输入框读的是同一个派生值
    # （见 Settings.system_prompt_limit），不写死在任何一处。
    agent_system_prompt_max_chars: int = 48000
    # 模型调用总截止时间（秒）。
    model_timeout_seconds: float = 90.0
    # 模型响应流中相邻事件的最大等待时间（秒）。持续有 token 返回时不会触发。
    model_idle_timeout_seconds: float = 90.0
    # 一次 Agent 运行内允许的最大工具调用轮次，防止无限循环。
    #
    # 一轮 = 一次模型请求 + 它请求的全部工具。所以这个数字同时是
    # 「一次运行最多能调几轮工具」和「最多能发几次模型请求」。
    # 4 只够做一次问答式检索；探索型任务（复刻网站、跨文件重构）会在
    # 「还在查资料」时就把额度烧完，连收尾回答的一轮都不剩——默认值
    # 因此按「探索 → 实现 → 验证」一个最小闭环来定，不再按单轮问答来定。
    # 成本敏感部署可以用运行时配置调回小值（上限见 runtime_config）。
    max_tool_iterations: int = 1000
    # ---- 运行时硬上限（时长 / 工具调用次数）----
    # 与 max_tool_iterations 的区别：轮次管「模型往返几次」，这两项管
    # 「一次运行最多跑多久、最多真正执行多少次工具」。
    # **默认 0 = 关闭**，对现有行为零影响；运维可用运行时配置按租户打开。
    # 触发时不算失败：用已有回答收尾，并写一条 run.limit_reached 审计事件。
    max_run_seconds: float = 0.0
    max_tool_calls_per_run: int = 0
    # 同一工具 + 同一参数连续出现超过这个次数就停止运行；0 = 关闭。
    # 只防「模型原地打转」，不替代 max_tool_calls_per_run 的全局次数上限。
    max_repeated_tool_calls: int = 40
    # ---- 计费（V0.4）----
    # 模型价格表，JSON：{"gpt-4o": {"input": 2.5, "output": 10.0}, "default": {...}}
    # 单位是「每 100 万 token 的价格」，币种由 model_price_currency 决定。
    # **仓库里不放价格**：价格随供应商变动，写死在代码里必然过期。
    model_prices: str = ""
    model_price_currency: str = "USD"
    model_governance: dict[str, ModelGovernancePolicy] = Field(default_factory=dict)
    # Secret 加密密钥（base64 的 32 字节）。**必须由运维注入**，不在仓库里。
    # 留空时 Secret 功能拒绝写入（503），也不会降级成明文。
    secrets_key: str = ""
    # KMS/HSM 信封加密（P2）。打开后新写入的 Secret / 渠道配置用 DEK + KEK，
    # SECRETS_KMS_KEYS 形如 {"1":"<base64 32 字节>","2":"..."}；
    # 旧版 SECRETS_KEY 密文仍可按 `nonce.cipher` 格式解密，便于迁移期双读。
    secrets_kms_enabled: bool = False
    secrets_kms_keys: str = ""
    secrets_kms_active_version: int = 1
    # 备份落盘加密口令（base64 32 字节）。留空 = 备份保持明文 JSON。
    backup_encryption_key: str = ""
    local_model_catalog_path: str = ".local/model-catalog.sqlite3"
    # 认证开关。默认开启；只有本地开发才应该关掉（关掉等于匿名可写）。
    auth_enabled: bool = True
    # 初始管理员密钥。留空则首次启动自动生成并在日志中打印一次。
    bootstrap_admin_api_key: str = ""
    # 用户名密码登录的引导管理员。
    # **默认留空**：平台不再出厂就带一个公开的默认口令（原先是 admin/admin）。
    # 留空 = 不建引导账号，进台走「首启向导」（POST /api/v1/setup/admin）或
    # bootstrap admin key。显式配置则启动时建号。
    bootstrap_admin_username: str = "admin"
    bootstrap_admin_password: str = ""
    # 从**挂载文件**读引导口令（Docker secret / K8s Secret 的标准形态）。
    # 与 BOOTSTRAP_ADMIN_PASSWORD 二选一，同时配置视为配置错误；
    # 文件读不到或为空时启动直接失败，不静默回落（见 core/secret_files.py）。
    bootstrap_admin_password_file: str = ""
    # 密码登录会话有效期（小时）。
    password_session_hours: int = 12
    # ---- OIDC / JWT（可选，与 API Key 并存）----
    oidc_issuer: str = ""
    oidc_audience: str = ""
    oidc_jwks_url: str = ""
    # 从哪个 claim 取角色；取不到或非法时回落到 oidc_default_role
    oidc_role_claim: str = "role"
    oidc_default_role: str = "viewer"
    # 从哪个 claim 取租户；取不到时落到默认租户
    oidc_tenant_claim: str = "tenant"
    # true 时要求 OIDC 用户必须已加入该租户（没有 membership 直接 403）
    oidc_require_membership: bool = False
    oidc_algorithms: str = "RS256"
    oidc_jwks_cache_seconds: int = 300
    # 每个密钥每分钟允许的请求数；0 表示不限流。
    rate_limit_per_minute: int = 120
    # 限流后端：memory（进程内）或 redis（多副本共享）
    rate_limit_backend: str = "memory"
    redis_url: str = ""
    # 每个密钥 24 小时内允许发起的 Agent 运行数；0 表示不限额。
    daily_run_quota: int = 200
    # ---- 多渠道网关 ----
    # 单个渠道实例每分钟最多接收多少条平台回调；0 表示不限。
    # 平台回调没有 API Key，按渠道限流是防止回调地址泄露后被刷。
    channel_rate_limit_per_minute: int = 60
    # 渠道出站请求（token / 发送回复）的超时秒数。
    channel_http_timeout_seconds: float = 10.0
    # 入站图片下载（P1 后续）：默认关；打开后适配器会把图片下载成 data URL 交给视觉模型。
    channel_media_enabled: bool = False
    channel_media_max_bytes: int = 10 * 1024 * 1024
    # 单条入站消息处理上限（秒）：超过就把 channel_events 记 failed，
    # 而不是让它无声地卡在 received。
    channel_gateway_timeout_seconds: float = 120.0
    # 同一个渠道实例最多同时处理多少条消息；满了回 503，让平台自己重试。
    channel_gateway_max_inflight: int = 100
    # L2 独立进程模式：网关进程与后端之间的服务凭据。
    # 为空 = 内部接口关闭（默认走 L1 进程内调度）。
    channel_gateway_service_key: str = ""
    # 轮换期保留的上一把服务凭据：后端接受新旧两把，网关只用当前那把。
    channel_gateway_service_key_previous: str = ""
    # 内部接口请求体上限；L2 图片以 base64 回传，需要容纳 ~10 MiB 原图。
    channel_gateway_internal_max_bytes: int = 12 * 1024 * 1024
    # 服务签名的有效时间窗（秒）；超过就拒绝，避免重放。
    channel_gateway_service_skew_seconds: int = 60
    # 群聊触发策略：mention = 只有被 @ 才处理；always = 每条群消息都处理。
    # 私聊恒为 always。平台适配器把 is_group / mentioned 放进 Subject.metadata。
    channel_group_activation: str = "mention"
    # MCP 服务器清单，形如 MCP_SERVERS='{"echo": {"command": "python", "args": ["-m", "srv"]}}'
    mcp_servers: dict[str, McpServerConfig] = Field(default_factory=dict)
    data_egress_enabled: bool = False
    data_egress_allowlist: dict[str, list[str]] = Field(default_factory=dict)
    # ---- 数据分级（sensitivity，V0.5）----
    # 总开关，默认关：关闭时全链路按 L1 处理，行为与引入分级之前逐字节一致。
    # 打开后，未显式打标的资源按 default_sensitivity 处理（不是"不限制"）。
    # 两项都在运行时配置白名单里，支持租户级覆盖与热生效。
    sensitivity_enabled: bool = False
    # 租户默认级别：L1 / L2 / L3 / L4，默认 L1（不额外限制）。
    default_sensitivity: str = "L1"
    # 是否允许把 L4（绝密）产物下载到本地。默认关：绝密数据一旦落到员工电脑，
    # 平台的水印、审计、撤销共享都失效。平台内预览不受此开关影响。
    sensitivity_l4_download: bool = False
    # P2 自动分级：rules（默认，纯本地规则）/ llm（调用网关模型，需模型可用）。
    sensitivity_classifier: str = "rules"
    # llm 分类器用的模型；留空用 MODEL_NAME。
    sensitivity_classifier_model: str = ""
    # 文件级不可见水印：下载时把指纹写进文件（仅分级开关打开时生效）。
    watermark_embed_enabled: bool = True
    watermark_embed_max_bytes: int = 20 * 1024 * 1024
    # 单次 MCP 调用允许的最长等待（秒），与工具自身的 timeout 取较小值。
    mcp_timeout_seconds: float = 30.0
    # MCP 连接空闲多久后回收（秒）；0 表示每次调用都重连
    mcp_idle_seconds: float = 60.0
    # 已安装的 MCP 服务器目录：平台超管从市场装进来的服务器落在这里。
    # 空表示用内置默认路径（backend/mcp/servers）。
    # 与 plugin_dir 同信任级别——一条 command 就是一次任意进程启动，
    # 所以只有平台超管能通过 API 写入，见 docs/features/tools/mcp-servers.md。
    mcp_server_dir: str = ""
    # MCP 市场目录：运维投放 MCP 服务器包的地方。空表示用内置默认路径
    # （backend/market/mcp）。市场里的条目**只读可浏览**，安装需要平台超管。
    mcp_market_dir: str = ""
    # MCP 子进程允许继承的宿主环境变量（逗号分隔）。**默认空**：
    # 子进程只拿到内置的系统白名单 + 服务器自己声明的 env，
    # 避免数据库连接串、模型密钥被带进第三方进程。
    mcp_inherit_env: str = ""
    # streamable-http 传输的单次请求超时（秒）
    mcp_http_timeout_seconds: float = 30.0
    # 连接器（Connector）：用户在控制台自己授权的第三方 MCP 接入。
    # **默认关闭**——它把「MCP 服务器只能由运维声明」这条信任边界扩到用户授权，
    # 关闭时 /connectors/* 一律 404，既有 MCP 路径逐字节不变。
    # 见 docs/features/integrations/connectors.md。
    connectors_enabled: bool = False
    # 连接器目录 JSON 的路径；空表示用内置 backend/app/connector_catalog.json
    connector_catalog_path: str = ""
    # 平台超管为各连接器注册的 OAuth 应用，形如
    # CONNECTOR_OAUTH_CLIENTS='{"notion": {"client_id": "...", "client_secret": "..."}}'。
    # 授权端点 / 令牌端点 / scope 在目录里，这里只放凭据。
    connector_oauth_clients: dict[str, ConnectorOAuthClient] = Field(default_factory=dict)
    # 连接器 OAuth 的回跳地址。留空则用当前请求的 base_url 推导：
    # {base}/api/v1/connectors/oauth/callback。反代部署务必显式配置。
    connector_oauth_redirect_uri: str = ""
    # 授权 state（签名无状态令牌）的有效期（秒）
    connector_oauth_state_ttl_seconds: int = 600
    # 授权完成后前端落地页。默认 /settings；留空则用第一个 CORS origin（没配则用相对路径）。
    connector_oauth_success_url: str = ""
    # ── 实例互联 Bridge（docs/features/integrations/instance-bridge.md）────────
    # 总开关。默认关：不建连、不读 bridge_connections 表、不注册 WS 端点行为，
    # 既有测试与既有行为逐字节不变。
    bridge_enabled: bool = False
    # 是否允许 `http://` / `ws://` 对端。默认只收 https/wss；仅测试环境可放宽。
    bridge_allow_insecure: bool = False
    # 本实例的标识（hello 帧里报给对端）。留空则按「应用名 + 主机名」推导，
    # 同一台机器重启后不变；多副本部署应显式配置成不同值。
    bridge_instance_id: str = ""
    # 心跳间隔（秒）：两端都在 30s 内没收到任何帧就判死并重连。
    bridge_heartbeat_seconds: float = 30.0
    # 单条隧道请求的响应超时（秒）。设计口径是「快速失败」，不挂住前端。
    bridge_request_timeout_seconds: float = 5.0
    # 流式响应（SSE）整体上限。超过就断流并记 bridge.stream_timeout。
    bridge_stream_timeout_seconds: float = 120.0
    # 单帧上限（字节）。超限直接拒绝，不做分片。
    bridge_max_frame_bytes: int = 1024 * 1024
    # 单连接并发请求上限与每秒请求上限；超限 429。
    bridge_max_concurrent: int = 16
    bridge_qps: int = 20
    # 令牌桶容量。0 表示与 `bridge_qps` 相同（允许一秒的突发）。
    bridge_qps_burst: int = 0
    # 对端在同一连接上连续多少次超限后强制断开（让对端退避重连）。
    # 0 表示只回 429、不断开。
    bridge_rate_limit_strikes: int = 5
    # 建连/握手超时与重连退避上限（秒）。
    bridge_connect_timeout_seconds: float = 10.0
    bridge_reconnect_max_seconds: float = 30.0
    # 单实例最多维护多少条出站连接（防止一个租户建几百条把进程拖垮）。
    bridge_max_connections: int = 8
    # 插件目录：放进去的子目录会被发现成工具。空表示用内置默认路径（backend/plugins）。
    # 这里只决定"发现哪些插件"，**不接受通过 API 写入**——插件的命令行属于
    # 运维配置，和 MCP_SERVERS 同一信任级别，见 docs/features/tools/plugin-protocol.md。
    plugin_dir: str = ""
    # 插件市场目录：运维投放插件包的地方。空表示用内置默认路径
    # （backend/market/plugins）。市场里的条目**只读可浏览**，
    # 安装/上传需要平台超管——见 docs/features/tools/plugin-protocol.md。
    plugin_market_dir: str = ""
    # v3 插件有 requirements.txt 时，是否允许在首次启动前创建独立虚拟环境并安装依赖。
    # 安装插件本身只有平台超管能做；这里控制的只是把平台超管放进来的依赖装进包自己的 .venv。
    plugin_install_dependencies: bool = True
    # 单个插件允许返回的最大字节数
    plugin_max_output_bytes: int = 65536
    # 历史装不下时用摘要替代"整条丢弃"；只在超过预算的 trigger_ratio 时触发
    context_summary_enabled: bool = True
    context_summary_trigger_ratio: float = 0.8
    # 工具循环中每隔多少轮做一次软预算压缩；0 = 关闭。
    context_compact_interval_turns: int = 8
    context_summary_keep_messages: int = 6
    context_summary_max_chars: int = 2000
    context_summary_semantic_threshold: float = 0.15
    context_summary_factual_threshold: float = 0.9
    # 摘要请求的输入上限（P0 开关）。默认关：关闭时行为与之前完全一致。
    # 打开后按 token 两档裁剪输入，只有厂商明确报「上下文超窗」才降级。
    # 见 docs/features/conversations/summarization-limits.md。
    context_summary_limits_enabled: bool = False
    # 正常摘要请求的输入上限（token，按 chars/3.2 估）
    context_summary_input_token_limit: int = 8000
    # 超窗后重试的输入上限（token）
    context_summary_input_retry_token_limit: int = 4000
    # 仍然超窗时写占位摘要，并只保留最近这么多条（其余视为已覆盖）
    context_summary_placeholder_keep_messages: int = 20
    # 渐进式工具加载（默认关）：工具数/字符超阈值时，只把一部分工具给完整 schema，
    # 其余只给「名字 + 一句话」，由 tool_search 按需加载。
    # 见 docs/features/tools/progressive-tool-loading.md。
    agent_tool_binding_limit: int = Field(default=500, ge=1)
    tool_search_enabled: bool = False
    tool_search_min_tools: int = 24
    tool_search_min_chars: int = 24000
    tool_search_top_k: int = 5
    tool_search_ranking: str = "lexical"
    tool_search_embedding_timeout_seconds: float = 2.0
    tool_search_embedding_failure_threshold: int = 3
    tool_search_embedding_cooldown_seconds: float = 30.0
    tool_search_hybrid_lexical_weight: float = 0.35
    # Code Mode（Monty 轻量 Python 编排，默认关闭）：模型写一段 Python 编排本会话已授权的工具。
    # 见 docs/features/execution/code-mode.md。
    code_mode_enabled: bool = False
    code_mode_timeout_seconds: float = 10.0
    code_mode_memory_mb: int = 64
    code_mode_max_recursion_depth: int = 100
    code_mode_max_calls: int = 20
    code_mode_max_output_chars: int = 8000
    code_mode_max_code_chars: int = 20000
    # 审批暂停时保存的 Monty 快照原始字节上限；超过则不暂停，本次 Code Mode 失败。
    code_mode_max_snapshot_bytes: int = 8 * 1024 * 1024
    # 可选：给审批快照做 HMAC-SHA256 签名。空表示只存 SHA-256 完整性校验，不做认证。
    code_mode_snapshot_hmac_key: str = ""
    # 上一个签名密钥：轮换期间用于验签旧快照；新快照只用当前 key 签名。
    code_mode_snapshot_hmac_key_previous: str = ""
    # 快照放哪：db（默认，随 run 行进库）或 storage（使用 STORAGE_BACKEND 配置的存储后端）。
    code_mode_snapshot_backend: str = "db"
    code_mode_max_workers: int = 2
    code_mode_type_check: bool = True
    # 类型检查失败后，模型若直接收尾，自动催它修正并重试的次数；0 = 关闭。
    code_mode_type_retry_limit: int = 1
    code_mode_allow_write: bool = False
    # 是否把需要人工审批的工具也暴露给 Code Mode（调用时挂起 Monty 快照）。
    code_mode_allow_approval: bool = True

    @model_validator(mode="after")
    def validate_runtime_budgets(self) -> "Settings":
        if not 0 < self.context_summary_trigger_ratio <= 1:
            raise ValueError("context_summary_trigger_ratio must be within (0, 1]")
        if self.context_summary_max_chars <= 0:
            raise ValueError("context_summary_max_chars must be positive")
        if self.context_summary_input_retry_token_limit <= 0:
            raise ValueError("context_summary_input_retry_token_limit must be positive")
        if self.context_summary_input_retry_token_limit > self.context_summary_input_token_limit:
            raise ValueError("context summary retry budget cannot exceed the primary budget")
        if self.context_summary_placeholder_keep_messages < 0:
            raise ValueError("context_summary_placeholder_keep_messages cannot be negative")
        if self.tool_search_embedding_timeout_seconds <= 0:
            raise ValueError("tool_search_embedding_timeout_seconds must be positive")
        if self.tool_search_ranking not in {"lexical", "embedding", "hybrid"}:
            raise ValueError("tool_search_ranking must be lexical / embedding / hybrid")
        if not 0 <= self.tool_search_hybrid_lexical_weight <= 1:
            raise ValueError("tool_search_hybrid_lexical_weight must be within [0, 1]")
        if self.subagent_batch_max_concurrency <= 0:
            raise ValueError("subagent_batch_max_concurrency must be positive")
        if self.subagent_batch_task_timeout_seconds <= 0 or self.subagent_batch_total_timeout_seconds <= 0:
            raise ValueError("subagent batch timeouts must be positive")
        if self.subagent_batch_total_run_budget < self.subagent_batch_max_tasks:
            raise ValueError("subagent batch total run budget must cover every task once")
        if self.code_mode_timeout_seconds <= 0:
            raise ValueError("code_mode_timeout_seconds must be positive")
        if self.code_mode_memory_mb <= 0:
            raise ValueError("code_mode_memory_mb must be positive")
        if self.code_mode_max_recursion_depth <= 0:
            raise ValueError("code_mode_max_recursion_depth must be positive")
        if self.code_mode_max_calls <= 0:
            raise ValueError("code_mode_max_calls must be positive")
        if self.code_mode_max_output_chars <= 0:
            raise ValueError("code_mode_max_output_chars must be positive")
        if self.code_mode_max_code_chars <= 0:
            raise ValueError("code_mode_max_code_chars must be positive")
        if self.code_mode_max_snapshot_bytes <= 0:
            raise ValueError("code_mode_max_snapshot_bytes must be positive")
        if self.code_mode_snapshot_hmac_key_previous and not self.code_mode_snapshot_hmac_key:
            raise ValueError("code_mode_snapshot_hmac_key_previous requires code_mode_snapshot_hmac_key")
        if self.code_mode_snapshot_backend not in {"db", "storage"}:
            raise ValueError("code_mode_snapshot_backend must be db or storage")
        if self.code_mode_max_workers <= 0:
            raise ValueError("code_mode_max_workers must be positive")
        if self.code_mode_type_retry_limit < 0:
            raise ValueError("code_mode_type_retry_limit must be non-negative")
        return self

    # 会话历史版本：每轮对话落库后存一版快照，只保留最近 N 版；<=0 关闭。
    conversation_version_retention: int = 20
    # 工具循环里累积的工具结果不受上面的预算约束（它们不是历史，是本次新产生的）。
    # 打开这个开关后，每次请求前会把消息裁回预算内——assistant 的工具调用消息与
    # 它的 tool 结果成对处理，不会拆散成非法序列。关掉则保持旧行为（可能超预算）。
    context_tool_loop_trim_enabled: bool = True
    # 长期记忆：每次运行按相关度注入若干条
    memory_enabled: bool = True
    memory_inject_limit: int = 5
    memory_min_score: float = 0.12
    # 单个会话最多提炼多少条记忆
    memory_distill_limit: int = 5
    # 独立记忆库（prism-memory）：sqlite / postgres；空 = 跟随 DATABASE_URL
    memory_backend: str = ""
    # 记忆库落盘目录；空 = 与控制面 SQLite 同目录的 memory/ 子目录
    memory_dir: str = ""
    # 可选语义向量索引（默认关；复用知识库的 Embedding 配置，写入时同步索引）
    memory_vector_enabled: bool = False
    # 对话结束把这一轮写成 L0 证据（默认关：先把脱敏与保留策略定下来）
    memory_capture_enabled: bool = False
    # 后台按会话增量提炼（L0 -> L1 -> L2）；默认关
    memory_extract_enabled: bool = False
    # 提炼模型；空 = 用 Agent 自己的模型
    memory_extract_model: str = ""
    # 本地模型（Ollama）：MODEL_PROVIDER=ollama 时使用
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:7b"
    # OpenAI 兼容的流式接口默认不返回 usage，要显式要 stream_options。
    # 个别兼容服务不认这个字段（会 400），那时会自动退回不带它再试一次；
    # 也可以直接关掉这个开关，彻底不发送该字段。
    model_stream_include_usage: bool = True
    # ---- AI 网关（多上游路由 / 韧性 / 配额）----
    # 上游清单：id → 连接信息（JSON）。**空 = 用旧配置合成单上游**，
    # 这样现有部署与测试零改动，行为与今天逐字节一致。
    model_providers: dict[str, ProviderConfig] = Field(default_factory=dict)
    # 路由规则（JSON 数组）。空 = 落到第一个上游。
    model_routes: list[RouteConfig] = Field(default_factory=list)
    # 一次模型请求最多尝试几次（**含首次**）。默认 2 = 最多重试 1 次。
    model_retry_max_attempts: int = 2
    # 指数退避基数（毫秒）：200ms * 2^n + jitter
    model_retry_backoff_ms: int = 200
    # 一次模型请求的总截止时间（秒）。0 = 沿用 MODEL_TIMEOUT_SECONDS。
    model_request_deadline_seconds: float = 0.0
    # 单次回复的输出 token 上界，用于**预估**（准入门槛，不是计费依据）。
    model_max_output_tokens: int = 2048
    # 单次运行的 token 预算（保险丝）。超了就停下工具循环收尾，**不是错误**。0 = 关。
    max_tokens_per_run: int = 200000
    # 熔断：滑动窗口样本数 / 错误率阈值 / 冷却时间
    gateway_circuit_window_seconds: float = 30.0
    gateway_circuit_min_samples: int = 20
    gateway_circuit_error_rate: float = 0.5
    gateway_circuit_cooldown_seconds: float = 15.0
    # 熔断状态后端：memory（进程内，默认）/ redis（多副本共享，复用 REDIS_URL）。
    gateway_circuit_backend: str = "memory"
    # token 估算：chars（默认，chars/3.2）/ tiktoken（可选依赖，缺了自动回退）。
    gateway_tokenizer: str = "chars"
    # 入站 OpenAI 兼容层（P4）。默认关闭：开启后 /v1/chat/completions 才可用。
    gateway_inbound_enabled: bool = False
    # 入站请求的每密钥每分钟上限；0 = 不限。走现有 memory / Redis 限流后端。
    gateway_inbound_rate_limit_per_minute: int = 60
    # 硬配额总开关（灰度用）。关掉时网关只做路由与韧性，不预留额度。
    quota_enabled: bool = True
    # token 配额计数后端：db（默认，DB 事务条件更新）/ redis（多副本共享计数）
    gateway_quota_backend: str = "db"
    # 预留的有效期（秒）：到期仍未结算的预留会被回收，否则进程崩溃会永久占住额度。
    quota_reservation_ttl_seconds: float = 3600.0
    # 回收循环：是否启动、轮询间隔（秒）
    quota_reclaim_enabled: bool = True
    quota_reclaim_tick_seconds: float = 60.0
    # 数据库里没有对应限额时用的**默认**额度（token / 窗口）。0 = 不限。
    quota_key_daily_tokens: int = 0
    quota_agent_daily_tokens: int = 0
    quota_tenant_daily_tokens: int = 0
    quota_global_daily_tokens: int = 0
    # ---- 按工具调用次数配额 ----
    # 与 token 配额是两条独立的账：这里数「工具被调了多少次」。
    # 总开关关掉时网关不做任何工具计数。
    tool_quota_enabled: bool = True
    # 数据库里没有对应限额时用的默认额度（调用次数 / 日窗口）。0 = 不限。
    tool_quota_key_daily_calls: int = 0
    tool_quota_agent_daily_calls: int = 0
    tool_quota_tenant_daily_calls: int = 0
    tool_quota_global_daily_calls: int = 0
    # ---- 人工审批（HITL）----
    # 待审批多久后自动过期（秒）。0 = 永不超时（保持旧行为：一直挂着）。
    approval_ttl_seconds: float = 86400.0
    # 超时回收循环：是否启动、轮询间隔（秒）
    approval_sweep_enabled: bool = True
    approval_sweep_tick_seconds: float = 60.0
    # ---- 资源级授权（ABAC）----
    # 总开关。关掉后所有 ABAC 规则都不生效，退回纯 RBAC。
    abac_enabled: bool = True
    # admin 默认不受 ABAC 约束，避免「写了一条规则把自己锁在外面」。
    # 需要连 admin 一起管时把它设为 false（此后只有平台超管能兜底）。
    abac_admin_bypass: bool = True
    # ---- 语义缓存（V1.2）----
    # 总开关；Agent 还需在自己的配置里显式开启。默认关，升级不改变现有行为。
    semantic_cache_enabled: bool = False
    # 余弦相似度阈值：越高越保守（0.97 ≈ 几乎同一句话）。
    semantic_cache_threshold: float = 0.97
    # 缓存存活时间（秒）；到期不命中，由清理任务删除。
    semantic_cache_ttl_seconds: int = 86400
    # 同一 Agent 最多保留多少条；按最近创建排序，超出淘汰最旧。
    semantic_cache_max_entries: int = 200
    semantic_cache_sweep_enabled: bool = True
    semantic_cache_sweep_tick_seconds: float = 600.0
    # ---- Prompt 防火墙 / 内容审核（V1.2）----
    # 总开关；默认关。开启后按租户策略检查输入与输出。
    guardrail_enabled: bool = False
    prompt_injection_mode: Literal["off", "audit", "enforce"] = "enforce"
    prompt_semantic_mode: Literal["off", "audit", "enforce"] = "audit"
    prompt_semantic_dir: str = ".local/injection-model"
    prompt_semantic_threshold: float = Field(default=0.75, ge=0, le=1)
    # 规则引擎内部错误时的默认动作：true=放行并记事件，false=拒绝。
    guardrail_fail_open: bool = True
    # 模型 rail 的默认超时（秒）；单条策略可用 timeout_seconds 覆盖。
    guardrail_model_timeout_seconds: float = Field(default=15.0, ge=0.1, le=120)
    # 命中后是否额外写审计（事件表始终写；审计用于跨系统追溯）。
    guardrail_audit_enabled: bool = True
    # ---- 通用流程节点（V1.2：http / form / delay / subflow）----
    # HTTP 节点：超时、响应截断、主机白名单；默认禁止私网/环回/元数据地址。
    workflow_http_timeout_seconds: float = 10.0
    workflow_http_max_response_bytes: int = 256 * 1024
    # 逗号分隔；为空表示「允许所有公网主机」。设了就只允许这些后缀。
    workflow_http_allowed_hosts: str = ""
    # 测试 / 内网自托管需要访问私网时显式打开；生产不要开。
    workflow_http_allow_private: bool = False
    # 子流程最大嵌套深度（A 调 B 为 1 层）。
    workflow_subflow_max_depth: int = 5
    # delay 节点最大等待秒数与回收循环。
    workflow_delay_max_seconds: int = 86400
    workflow_delay_sweep_enabled: bool = True
    workflow_delay_sweep_tick_seconds: float = 5.0
    workflow_node_lease_seconds: float = 60.0
    workflow_node_heartbeat_seconds: float = 15.0
    workflow_outbox_max_attempts: int = 8
    workflow_outbox_retry_base_seconds: float = 2.0
    workflow_outbox_retry_max_seconds: float = 300.0
    workflow_cancel_timeout_seconds: float = 30.0
    # ---- 审计哈希链的外部锚定 ----
    # 默认关闭：锚定会写外部介质，不应在开发/测试里隐式发生。
    audit_anchor_enabled: bool = False
    # file：追加写本地只追加文件；http：POST 到外部透明日志端点；
    # db：只记本库（能检出「尾部被删」）；none：完全不锚定。
    audit_anchor_backend: str = "file"
    # 留空时用 ARTIFACT_DIR/audit-anchors.log
    audit_anchor_path: str = ""
    audit_anchor_url: str = ""
    # 可选 Bearer token，发给外部锚定端点
    audit_anchor_token: str = ""
    audit_anchor_interval_seconds: float = 300.0
    audit_anchor_http_timeout_seconds: float = 5.0
    # 每轮最多补发多少条未发布成功的锚点
    audit_anchor_flush_limit: int = 20
    # 备份导入的大小上限（字节），默认 20 MB
    backup_max_bytes: int = 20 * 1024 * 1024
    # ---- 自定义头像 ----
    # 单张头像的大小上限（字节）与像素边长上限（防解压炸弹）
    avatar_max_bytes: int = 256 * 1024
    avatar_max_dimension: int = 4096
    # 知识库：切块大小、重叠、默认召回条数与单次扫描上限
    knowledge_chunk_size: int = 800
    knowledge_chunk_overlap: int = 100
    knowledge_top_k: int = 4
    knowledge_max_scan_chunks: int = 5000
    # 嵌入后端：local-hash（本地稳定哈希，零依赖、维度 1024）/ onnx（本地 ONNX 模型）。
    # **默认 local-hash**：换实现会改变向量空间，老知识库必须重新索引，
    # 所以默认路径逐字节不变是硬要求。
    knowledge_embedding_backend: str = "local-hash"
    knowledge_remote_embedding_base_url: str = ""
    knowledge_remote_embedding_api_key: str = ""
    knowledge_remote_embedding_model: str = ""
    knowledge_remote_embedding_dimension: int = 0
    knowledge_remote_embedding_batch_size: int = 16
    knowledge_remote_embedding_timeout_seconds: float = 20.0
    knowledge_remote_embedding_min_score: float = 0.3
    # ONNX 后端的模型与 tokenizer 路径（留空 = 不可用）。
    knowledge_onnx_model_path: str = ""
    knowledge_onnx_tokenizer_path: str = ""
    # ONNX 模型目录：一个子目录 = 一个模型（model.onnx + tokenizer.json）。
    # **只做目录，不做下载**：模型文件与许可证由部署方自己放进来。
    knowledge_onnx_models_dir: str = ".local/onnx-models"
    # 按目录名选模型；配了它就优先于上面两个显式路径（见 onnx_catalog.py）。
    knowledge_onnx_model_name: str = ""
    # 单次推理的批量上限与超时（秒）。onnxruntime 会话 CPU 密集且不可重入。
    knowledge_onnx_max_batch: int = 16
    knowledge_onnx_timeout_seconds: float = 10.0
    # lexical：词面覆盖率（默认，可用本地向量时更准）；vector：余弦相似度
    grounding_authority: dict[str, dict[str, list[AuthorityEntry]]] = Field(default_factory=dict)
    grounding_release_agents: dict[str, list[str]] = Field(default_factory=dict)
    grounding_minimum: dict[str, dict[str, int]] = Field(default_factory=dict)
    grounding_tools: dict[str, dict[str, list[str]]] = Field(default_factory=dict)
    ppt_review_models: dict[str, str] = Field(default_factory=dict)
    knowledge_review_models: dict[str, dict[str, str]] = Field(default_factory=dict)
    grounding_policies: dict[str, dict[str, GroundingPolicy]] = Field(default_factory=dict)
    knowledge_workspaces: dict[str, dict[str, str]] = Field(default_factory=dict)
    knowledge_ranking: str = "lexical"
    knowledge_keyword_candidate_limit: int = 100
    knowledge_vector_candidate_limit: int = 100
    knowledge_rerank_enabled: bool = False
    knowledge_rerank_base_url: str = ""
    knowledge_rerank_api_key: str = ""
    knowledge_rerank_model: str = ""
    knowledge_rerank_candidates: int = 24
    knowledge_rerank_timeout_seconds: float = 5.0
    # 单个上传文件的大小上限（字节），默认 5 MB
    knowledge_max_upload_bytes: int = 5 * 1024 * 1024
    # 上传后是否保留**原件**（原始字节）。默认关：关着时行为与从前一致，
    # 原件在索引成功后清理。打开后原件落在存储后端（knowledge/<tenant>/...），
    # 可下载/核对/重新解析；删文档或删库时一并清理。
    knowledge_keep_originals: bool = False
    # 聊天附件是否保留原始文件（默认开）。文本解析结果仍照旧进消息；
    # 原件走 StorageBackend，按会话消息的读取权限下载。
    chat_attachment_keep_originals: bool = True
    # 知识图谱：构建是显式动作，不启用 worker 时任务会一直 pending。
    knowledge_graph_enabled: bool = True
    # 抽取模型留空时复用 MODEL_NAME。构建会调用模型，显式触发才产生费用。
    knowledge_graph_model: str = ""
    knowledge_graph_tick_seconds: float = 2.0
    # 多分辨率社区：高于该关系强度的边组成更细的子社区。
    knowledge_graph_fine_edge_threshold: float = 7.0
    # 精确/模糊实体匹配都没有种子时，是否用当前 embedding 做向量实体链接。
    # 默认关闭，避免把重模型加载带进每次图谱检索。
    knowledge_graph_vector_linking_enabled: bool = False
    # ---- 索引队列（文件上传的慢路径）----
    # 是否启动后台索引 worker。关掉它，上传的文件会一直停在 pending。
    knowledge_index_enabled: bool = True
    # 轮询间隔（秒）与单轮最多处理的任务数
    knowledge_index_tick_seconds: float = 2.0
    knowledge_index_max_jobs_per_tick: int = 5
    # 多副本启动恢复：只把超过该时长仍 running 的任务重新排队，避免抢走其他副本正在跑的任务。
    knowledge_index_stale_job_seconds: int = 3600
    # 索引/下载 worker 在途任务的心跳间隔；心跳让长任务不被误判为进程中断。
    worker_heartbeat_seconds: float = 30.0
    # 原件暂存目录；留空则挂在 artifact 目录下
    knowledge_index_staging_dir: str = ""
    knowledge_retain_originals: bool = False
    # OCR 引擎：auto（默认，优先用本地引擎）/ local / pytesseract / disabled。
    # 选了 local 但没装依赖时，扫描件会带着「怎么装」的提示失败，而不是静默跳过。
    knowledge_ocr_provider: str = "auto"
    knowledge_ocr_languages: str = "chi_sim+eng"
    # 单份文档需要 OCR 的页数上限。5MB 的上传上限挡不住 500 页的扫描件，
    # 一页一秒就是好几分钟，队列会被它一个人堵住。
    knowledge_ocr_max_pages: int = 30
    # 解析 + OCR 的总耗时上限（秒）。OCR 卡在病态图片上时，没有超时
    # 整个索引队列会永久停在这一页。
    knowledge_index_extract_timeout_seconds: float = 300.0
    # 大 payload 旁路：工具结果超过这个长度就不进模型上下文，只给引用
    tool_result_offload_enabled: bool = True
    tool_result_offload_chars: int = 4000
    # 旁路信封里给模型看的预览长度
    tool_result_preview_chars: int = 400
    # 子代理：允许的最大嵌套层数（A 派 B 为 1 层）
    subagent_max_depth: int = 2
    subagent_batch_max_tasks: int = 8
    subagent_batch_max_concurrency: int = 4
    subagent_batch_task_timeout_seconds: float = 120.0
    subagent_batch_total_timeout_seconds: float = 300.0
    subagent_batch_total_run_budget: int = 16
    # 会话模式默认值：ask / plan / craft（见 services/conversations/conversation_modes.py）
    default_conversation_mode: str = "craft"
    # 定时任务：是否启动后台调度循环，以及轮询间隔（秒）
    # Disable maintenance in web replicas when running app.maintenance_worker separately.
    web_maintenance_enabled: bool = True
    cron_enabled: bool = True
    cron_tick_seconds: float = 30.0
    # 单次调度最多补跑多少个错过的任务（防止停机很久后一次性刷屏）
    cron_max_due_per_tick: int = 20
    # 回放已落库事件时的轮询间隔（秒）
    run_stream_poll_seconds: float = 0.2
    # 回放端点最长跟随多久（秒）；超时后以 stream.end(reason=timeout) 收尾
    run_stream_max_seconds: float = 120.0
    # 跨副本运行事件分发：memory（进程内）或 redis（Redis pub/sub）。
    run_stream_backend: str = "memory"
    run_stream_redis_prefix: str = "prism:run:"
    # 注入 system prompt 的技能内容字符上限，超出则截断。
    skill_max_chars: int = 8000
    # 允许 git 操作的仓库根目录（逗号分隔的绝对路径）。
    # **留空 = 不开放 git 能力**：仓库路径由用户给，而 git 的写操作
    # （stage / commit / discard）会真的改动别人的仓库，必须由运维
    # 先划定范围。根目录之外的路径一律拒绝。
    git_repository_roots: str = ""
    # 是否注册内置的浏览器工具（browser.*）。**默认关闭**：这组工具会拉起一个
    # 真实 Chromium 并让它访问任意站点，属于执行能力，该由运维显式打开。
    # 见 docs/features/tools/browser-automation.md。
    browser_enabled: bool = False
    # 额外打开 browser.eval_js（在页面里执行任意 JS）。**默认关闭，且是第二个开关**：
    # 它能读到 localStorage 里的令牌，属于「开了就等于给了页面级任意执行」的能力。
    # 打开后该工具仍带 requires_approval=True，每次调用都要人批。
    browser_eval_js_enabled: bool = False
    # Chromium / Chrome 可执行文件；留空交给 octop-browser 自己探测。
    browser_chrome_bin: str = ""
    # 登录态（Chrome user-data-dir）根目录；留空 = ARTIFACT_DIR/browser/profiles。
    # **不要**指到 ~/.octop-browser：那是上游 CLI 的单机默认路径，没有租户隔离。
    browser_profiles_dir: str = ""
    # 服务端默认无头；有界面的开发机上可以置 false 观察动作。
    browser_proxy_server: str = ""
    browser_headless: bool = True
    # 会话空闲多久后回收并杀掉 Chrome（分钟）。上游默认 0（不回收），
    # 服务端不能沿用：不回收就会一直攒进程。
    browser_idle_timeout_minutes: float = 10.0
    # 允许访问的主机名（逗号分隔，按后缀匹配）。**留空 = 不限制**，仅开发用；
    # 非空时 navigate 只放行命中清单的主机。注意浏览器流量不经过执行器的出口代理。
    browser_allowed_hosts: str = ""
    # 进程内并存的浏览器会话上限，超出时先回收最久未用的一个。
    browser_max_sessions: int = 4
    # ---- 电脑操作（computer.*）----
    # 是否注册「操作本机桌面」的工具（截屏 / 列窗口 / 键鼠输入）。
    # **默认关闭**：这组工具能把键盘输入与鼠标点击送到用户的真实桌面上，
    # 等于把 Agent 变成远程输入设备，属于最高一级的执行能力，
    # 必须由运维显式打开。见 docs/features/tools/computer-control.md。
    computer_enabled: bool = False
    # 截屏最长边（像素）。超过就等比缩小——一张 4K 截图的 base64 体积
    # 会直接顶穿模型的图片输入上限。
    computer_max_screen_edge: int = 1920
    # 单次截屏允许的最大字节数（原始位图）。超过就拒绝，不静默截断。
    computer_max_capture_bytes: int = 32 * 1024 * 1024
    # 授权有效期（秒）。授权是**有界**的：到期自动失效，
    # 撤销（revoke）立刻失效，不存在「一次授权永久有效」。
    computer_authorize_ttl_seconds: int = 300
    # 键鼠输入类操作是否每次都要人批。**默认开启**（True = 要批）。
    computer_require_approval: bool = True
    # 允许被操作的窗口标题白名单（逗号分隔，大小写不敏感的子串匹配）。
    # **留空 = 不限制窗口**，仅在 computer_enabled 显式打开时才生效。
    computer_allowed_windows: str = ""
    # ---- 联网检索（web_search / web_fetch）----
    # 和 browser.* 的分工：浏览器是「把页面跑起来看」，联网工具是
    # 「读公开网页的文本」。知识库/记忆没有答案时，后者成本低得多，
    # 也不会拉起 Chromium，所以默认可用；浏览器仍然默认关闭。
    #
    # web_fetch：抓一个公网 URL，抽正文纯文本。**默认开启**——它只把
    # URL 发出去，不携带租户数据；真正的出网治理仍由 DATA_EGRESS 与
    # POLICY 两层负责（默认拒绝未授权目的地）。
    web_fetch_enabled: bool = True
    # 单次抓取的响应字节上限（超过截断）与回灌给模型的字符上限。
    web_fetch_max_bytes: int = 512 * 1024
    web_fetch_max_chars: int = 20000
    # 允许抓取的主机名（逗号分隔，后缀匹配）。**留空 = 只拦私网**；
    # 非空时只放行清单内的主机（与 BROWSER_ALLOWED_HOSTS 同义）。
    web_allowed_hosts: str = ""
    # web_search：需要外部搜索服务，**留空 = 不注册该工具**。
    # 支持 tavily / serper / bocha 三种响应格式；未配置时代理端不会
    # 把工具暴露给模型（模型看不到不存在的工具，比看到再失败更好）。
    web_search_provider: str = ""
    # 搜索服务地址；留空用 provider 的官方地址。
    web_search_endpoint: str = ""
    # 搜索服务密钥。**只来自环境变量**，与 ProviderConfig 的立场一致。
    web_search_api_key: str = ""
    web_search_timeout_seconds: float = 15.0
    # 生成式图片：未配置 base_url / api_key / model 时**不注册** media.generate_image。
    # 只接受 OpenAI 兼容 /images/generations 返回的 b64_json，避免服务端去抓远端 URL。
    media_image_base_url: str = ""
    media_image_api_key: str = ""
    media_image_model: str = "gpt-image-1"
    media_image_timeout_seconds: float = 60.0
    # 生成式视频：异步任务；provider 走 OpenAI 兼容的 POST/GET /videos/generations。
    media_video_base_url: str = ""
    media_video_api_key: str = ""
    media_video_model: str = "sora-2"
    media_video_timeout_seconds: float = 30.0
    media_video_poll_interval_seconds: float = 10.0
    media_video_max_wait_seconds: float = 1800.0
    # 生成式音频：OpenAI 兼容 /audio/speech；未配置时**不注册** media.generate_audio。
    media_audio_base_url: str = ""
    media_audio_api_key: str = ""
    media_audio_model: str = "tts-1"
    media_audio_voice: str = "alloy"
    media_audio_timeout_seconds: float = 60.0
    media_audio_max_bytes: int = 20 * 1024 * 1024
    # 语音能力：STT 走 OpenAI 兼容 /audio/transcriptions，TTS 走 /audio/speech。
    # 未配置 base_url / api_key 时对应接口返回 503，不注册语音工具。
    voice_base_url: str = ""
    voice_api_key: str = ""
    voice_stt_base_url: str = ""
    voice_stt_api_key: str = ""
    voice_tts_base_url: str = ""
    voice_tts_api_key: str = ""
    voice_stt_route: str = "primary"
    voice_tts_route: str = "primary"
    voice_stt_backup_base_url: str = ""
    voice_stt_backup_api_key: str = ""
    voice_stt_backup_model: str = ""
    voice_tts_backup_base_url: str = ""
    voice_tts_backup_api_key: str = ""
    voice_tts_backup_model: str = ""
    voice_stt_model: str = "whisper-1"
    voice_tts_model: str = "tts-1"
    voice_tts_voice: str = "alloy"
    voice_timeout_seconds: float = 60.0
    voice_stt_max_bytes: int = 25 * 1024 * 1024
    # 实时语音流：WebSocket 接收音频块，按间隔用 STT 做滚动转写。
    voice_stream_enabled: bool = False
    voice_stream_partial_interval_seconds: float = 1.5
    # ---- 网页爬虫页面（工作区 /crawler）----
    # 页面是 ``scripts/crawl_site.py`` 的壳：表单参数交给子进程，产物落在
    # CRAWLER_DATA_DIR 下的租户目录。默认开启，但只能写受控目录、不能选任意路径。
    crawler_enabled: bool = True
    # 留空 = <backend>/data/crawls；所有租户共用根目录，按 tenant/job 分目录。
    crawler_data_dir: str = ""
    # 留空 = 仓库根目录下的 scripts/crawl_site.py（源码部署的默认位置）。
    crawler_script_path: str = ""
    # 任务参数上限与并发；页面本身也按这些值校验，不能只信前端。
    crawler_max_depth: int = 3
    crawler_max_pages: int = 200
    crawler_max_active_jobs: int = 2
    # 单个任务最长运行时间；超时后 terminate 子进程并标记失败。
    crawler_job_timeout_seconds: int = 1800
    # 仅本机调试：允许抓 127.0.0.1 / 私网。默认关闭。
    crawler_allow_private: bool = False
    # 日志读取上限，避免一次把几十 MB 的 run.log 塞进响应。
    crawler_log_tail_lines: int = 200
    # 是否注册内置的技能管理工具（skill.*）。**默认关闭**：
    # 这一组工具能往外网取东西、能往数据库写技能，属于执行能力，
    # 该由运维显式打开，而不是随平台一起默认开启。
    skill_manager_tools_enabled: bool = False
    # 技能来源允许访问内网地址。**默认拒绝**：
    # 技能可以从外网地址安装，而模型能决定那个地址——放开就等于让模型
    # 探测内网与云元数据服务。自托管内网场景才显式打开。
    skill_source_allow_private_hosts: bool = False
    # ---- V0.3 隔离执行器（Docker）----
    # 默认关闭：需要本机装好 Docker、并构建 rust-executor 之后才能启用。
    executor_enabled: bool = False
    # Explicit desktop opt-in. Never infer host execution from a Docker failure.
    desktop_shell_command: str = ""
    # 暂未接通目录沙箱的 Agent 采用封闭工具策略，由服务端部署配置指定。
    local_directory_restricted_agents: list[str] = Field(default_factory=list)
    local_directory_config_file: str = ""
    # 执行器可执行文件；允许带参数（按 POSIX 引号规则拆分），便于指向 cargo 产物。
    executor_command: str = "agent-executor"
    executor_image: str = "python:3.12-slim"
    executor_node_image: str = "node:22-alpine"
    # 内置 Office 能力镜像（docx/xlsx/pptx + LibreOffice + Poppler + 预览脚本）。
    # **留空 = 不开启**：配了它才会注册内置的 office.exec 工具与 office-documents 技能。
    # 镜像由 docker/executor-office/Dockerfile 构建，见 docs/features/tools/office-documents-skill.md。
    executor_office_image: str = ""
    # 要求镜像固定到 @sha256: 摘要；EXECUTOR_IMAGE_ALLOWLIST 非空时只允许清单内镜像
    executor_require_image_digest: bool = False
    executor_image_allowlist: str = ""
    # 容器用户 uid:gid；留空表示用后端进程自身的 uid:gid（Windows 上为 0:0）。
    executor_user: str = ""
    # 单次执行的硬上限；工具自身的 timeout_seconds 只能更小。
    executor_timeout_seconds: float = 30.0
    executor_memory_mb: int = 512
    executor_cpus: float = 1.0
    executor_pids_limit: int = 128
    executor_max_output_bytes: int = 65536
    executor_max_artifact_bytes: int = 5_242_880
    executor_max_artifacts: int = 20
    # 单次调用落盘的产物总量上限。
    executor_max_total_artifact_bytes: int = 20_971_520
    # 同时运行的容器数上限（每个后端进程）。
    executor_max_concurrency: int = 2
    # 工具超时之外，再给执行器多少秒收尾（杀容器、写结果）。
    executor_grace_seconds: float = 10.0
    # 沙箱后端：auto（默认，按任务选 OCI → bwrap → Docker）、docker、gvisor、bwrap、
    # oci（Linux 轻量）或 firecracker（microVM）。显式后端不会回退。
    # bwrap 需要系统 bwrap 与 socat；资源上限依赖 systemd-run，不支持输入挂载；
    # 网络白名单走 EXECUTOR_EGRESS_SOCKET 指定的宿主 Unix socket。
    # oci 需要宿主预置 rootfs（EXECUTOR_OCI_ROOTFS_MANIFEST）与 crun/runc/runsc；
    # rootless 下资源上限依赖 systemd-run；seccomp 可由 EXECUTOR_OCI_SECCOMP 提供；
    # 网络白名单走 EXECUTOR_EGRESS_SOCKET，rootfs 需含 socat 与 /bin/sh。
    # firecracker 需要 Linux + /dev/kvm + 内核镜像 + initramfs，
    # 对应 AGENT_EXECUTOR_FC_* 环境变量；没配好时执行器显式拒绝，不降级。
    executor_sandbox_backend: str = "auto"
    # 网络策略：none（默认，完全禁网）或 allowlist（经出口代理按白名单出网）。
    # 两者都由运维在服务端配置决定，模型与工具定义不能自带。
    executor_network_mode: str = "none"
    # 白名单条目（逗号分隔）。**与出口代理读的是同一个环境变量**
    # （EXECUTOR_EGRESS_ALLOWLIST）——白名单只有一份，代理执行它，
    # 后端把它带进请求只是为了让执行器做一次「确实声明了白名单」的检查。
    # 条目语义由代理解释：精确主机名 / .后缀 / CIDR / 主机名:端口。
    executor_egress_allowlist: str = ""
    # allowlist 模式下的出口代理地址，形如 http://host:port。
    executor_network_proxy: str = ""
    # Pre-created isolated Docker network containing only the egress proxy.
    # Required for allowlist mode so workloads cannot bypass HTTP_PROXY via bridge networking.
    executor_egress_network: str = ""
    # bwrap/OCI allowlist 使用的宿主 egress proxy Unix socket，必须与代理进程看到同一路径。
    executor_egress_socket: str = ""
    # 可选：出口代理共享 token。配置后 HTTP/SOCKS5 都要求认证；用户名由执行器按 job id 注入。
    executor_egress_token: str = ""
    # 可选：代理写出的 JSONL 拒绝事件文件。执行器读取本任务期间新增的条目并放进结果。
    executor_egress_event_log: str = ""
    # 可选：每任务规则目录。backend 在任务前写入 <job_id>.rules，代理按认证后的 job id 读取。
    # 设置后代理必须配置同一个目录（容器内对应路径），并配置 token，否则代理拒绝请求。
    executor_egress_rules_dir: str = ""
    # 可选：按工具收窄白名单的 JSON 映射，例如 {"run_shell": "api.example.com"}。
    # 每个工具条目必须是 EXECUTOR_EGRESS_ALLOWLIST 的子集；模型和工具定义不能自带。
    executor_egress_tool_allowlists: str = ""
    # 可选：按命令前缀进一步收窄，JSON 形如
    # {"run_shell": [{"prefix": "git ", "allowlist": "api.example.com"}]}。
    # 最长匹配前缀生效；必须同时配置规则目录和 token，且条目是当前工具白名单的子集。
    executor_egress_command_allowlists: str = ""
    # 可选：启用服务端动态命令前缀规则（数据库 + API）。仅当该工具没有静态命令条目时生效；
    # 动态规则仍必须是全局和工具白名单的子集，并要求规则目录与 token。
    executor_egress_dynamic_rules_enabled: bool = False
    # 以下三项随子进程环境传给 Rust executor，避免只写在 backend/.env 时丢失。
    executor_oci_runtime: str = "crun"
    executor_oci_rootfs_manifest: str = ""
    executor_oci_seccomp: str = ""
    # 持久化 executor 任务队列。同步 ExecutorClient API 保持兼容；该队列供长任务和
    # 客户端断线后继续执行使用。
    executor_job_worker_enabled: bool = False
    executor_job_worker_tick_seconds: float = 1.0
    executor_job_lease_seconds: float = 30.0
    executor_job_heartbeat_seconds: float = 5.0
    executor_job_cleanup_seconds: float = 60.0
    executor_job_max_attempts: int = 3
    # 产物落盘根目录（按租户 / 调用 id 分目录）。
    artifact_dir: str = "./artifacts"
    # 存储后端名：local（默认，行为与抽象化之前逐字节一致）
    # 或启动时注册过的其它实现。协议见 app/services/storage/base.py。
    storage_backend: str = "local"
    workspace_database_url: str = Field(default="", repr=False)
    workspace_storage_backend: str = ""
    # ---- 远端存储后端（WebDAV）----
    # URL 与凭据**只来自运维环境变量**，没有任何 API 能写入——与上游连接串、
    # MCP 的 command 同一信任级别。留空则 WebDAV 后端不可用。
    storage_webdav_url: str = ""
    storage_webdav_username: str = ""
    storage_webdav_password: str = ""
    # WebDAV 的 materialize 需要一个**宿主机真实路径**（下载、输入挂载都要），
    # 所以远端对象先落到这个本地缓存目录。空表示用 <artifact_dir>/.webdav-cache。
    storage_webdav_cache_dir: str = ""
    # ---- 远端存储后端（S3 兼容：AWS S3 / MinIO / 阿里云 OSS / 火山 TOS）----
    # endpoint + 桶 + 凭据同样只来自运维环境变量，没有任何 API 能写入。
    storage_s3_endpoint: str = ""
    storage_s3_bucket: str = ""
    # 签名作用域里的 region；MinIO 与多数自建网关用 us-east-1。
    storage_s3_region: str = "us-east-1"
    storage_s3_access_key: str = ""
    storage_s3_secret_key: str = ""
    # 桶内的公共前缀（可为空）。多环境共用一个桶时用它隔离。
    storage_s3_prefix: str = ""
    # true = 路径式（/bucket/key，MinIO 默认）；false = 虚拟主机式（bucket.host/key）。
    storage_s3_path_style: bool = True
    # 与 WebDAV 同理：materialize 的本地缓存目录，空表示 <artifact_dir>/.s3-cache。
    storage_s3_cache_dir: str = ""
    # ---- 图片工作区中间件 ----
    # 把执行器在工作区产出的图片回灌给模型（仅对支持视觉的模型生效）。
    # 字节只在构造模型请求的那一刻存在，不落库、不进会话历史。
    workspace_image_enabled: bool = True
    # 单张图片进模型前的字节上限；超过则先缩放，缩放后仍超则不放。
    workspace_image_max_bytes: int = 4 * 1024 * 1024
    # 单次工具调用最多回灌几张图片
    workspace_image_max_count: int = 4
    # 缩放后的最长边上限（像素）。多数视觉模型在 1568 以内最稳。
    workspace_image_max_edge: int = 1568
    # 执行工作目录的父目录；留空表示系统临时目录。
    executor_workdir: str = ""
    # ---- 终端会话（交互式终端）----
    # **默认关闭**：会话模式会让工作区在多条命令之间存活（可写），
    # 这是一条新能力，开了才有；关掉时 /terminal/exec 的行为逐字节不变。
    terminal_sessions_enabled: bool = False
    # 会话硬存活上限（秒）：从创建起算，到点强制回收。
    terminal_session_ttl_seconds: int = 600
    # 会话空闲回收（秒）：超过这个时间没有任何命令就回收。
    terminal_session_idle_seconds: int = 300
    # 单个租户同时存活的最大会话数。
    terminal_session_max_per_tenant: int = 4
    # 单个会话内最多执行多少条命令（防止拿会话当批处理跑）。
    terminal_session_max_commands: int = 200
    # 单个会话工作区在宿主上的体积上限（字节）；超过就不再接受新命令。
    terminal_session_max_workspace_bytes: int = 20_971_520
    # ---- 终端宿主直跑后端（**非隔离**，默认关闭）----
    # 打开后终端命令在后端进程的宿主上直接执行，不再经过 Docker 执行器。
    # 只适合个人开发机：没有容器边界，命令能读到后端进程能读到的一切。
    # 打开时优先于 EXECUTOR_ENABLED（显式选择宿主路径）。
    # 边界：白名单与危险选项校验不变；额外拒绝 find（可遍历全盘）、
    # 绝对路径、`..` 与 `~` 引用；cwd 固定在会话/临时工作区；
    # 环境变量只给最小集合；输出按 EXECUTOR_MAX_OUTPUT_BYTES 截断。
    terminal_local_enabled: bool = False
    # 额外加进 PATH 的目录（os.pathsep 分隔）。Windows 上留空会自动识别
    # Git for Windows 的 usr\bin（coreutils）——宿主上得有 ls/cat/grep 这些可执行文件。
    terminal_local_path: str = ""
    # ---- 持久化工作流（V0.4）----
    # inprocess（默认，零依赖）或 temporal（需要 temporalio + 一个 Temporal 服务）。
    workflow_backend: str = "inprocess"
    # 脚本节点：默认关闭。开启后代码仍在隔离执行器里跑，不在后端进程内 eval。
    workflow_script_node_enabled: bool = False
    # 脚本节点默认是否要先审批（推荐 true：任意代码与危险工具同级）
    workflow_script_require_approval: bool = True
    # 脚本执行的默认超时与镜像；镜像留空时用 EXECUTOR_IMAGE
    workflow_script_timeout_seconds: float = 10.0
    workflow_script_image: str = ""
    # 传给脚本的 input/scope 序列化后的大小上限（字节）
    workflow_script_max_input_bytes: int = 256 * 1024
    temporal_host: str = "localhost:7233"
    temporal_namespace: str = "default"
    temporal_task_queue: str = "agent-platform"
    # ---- OpenTelemetry ----
    # 默认关闭：埋点始终存在，但没有 provider 时是 no-op，成本接近于零。
    otel_enabled: bool = False
    otel_service_name: str = "agent-platform"
    environment: str = "local"
    # 形如 http://localhost:4318；配置后走 OTLP/HTTP 导出
    otel_exporter_otlp_endpoint: str = ""
    # 采样比例 0..1，1 表示全量
    otel_sample_ratio: float = 1.0
    log_level: str = "INFO"

    # ---- 缺口补齐批次的新开关（见 docs/features/planning/gap-closing-plan.md）----
    # 服务端 i18n：把错误文案按 Accept-Language 翻译。默认关——
    # 关着时错误响应体与从前逐字节不变（只有"文案不变"这一条被保证）。
    server_i18n_enabled: bool = False
    # 上下文占用的 token 口径。默认关——关着时 breakdown 的 payload
    # 与从前逐字节一致（字段级契约测试也按开关分两套断言）。
    context_token_breakdown_enabled: bool = False
    # 运行时配置管理（租户级覆盖，界面可改、可热生效）。默认关。
    runtime_settings_enabled: bool = False
    # 自动备份调度（把备份写到 StorageBackend，可指到远端 WebDAV）。默认关。
    backup_schedule_enabled: bool = False
    # 自动备份的 cron 表达式（复用 cron.py 的解析器）。
    backup_schedule_cron: str = "0 3 * * *"
    # 自动备份保留份数；超出后删最旧的。
    backup_retention: int = 7
    # ---- 数据留存清理（V0.5 P1，FR-7）----
    # 默认关：开通留存清理是一次显式动作，不能让升级顺手扫掉客户历史数据。
    retention_sweep_enabled: bool = False
    # 后台扫描间隔（秒）。默认一小时：留存是"天"级语义，扫太勤没有收益。
    retention_sweep_tick_seconds: float = 3600.0
    # 单次每个类别最多删多少条：长期没跑的租户不该在启动瞬间锁库几分钟。
    retention_batch_limit: int = 500
    # 派生表 network_egress_events 的保留天数；0 关闭。它不属于审计证据，
    # 因此不复用上面的数据类别策略，按这个独立开关清理。
    network_event_retention_days: int = 0
    # 自动备份的调度轮询间隔（秒）。
    backup_schedule_tick_seconds: float = 300.0
    # 模型下载任务（Ollama / ONNX）的后台 worker。默认关。
    model_download_worker_enabled: bool = False
    model_download_worker_tick_seconds: float = 5.0
    # 下载任务可能很久；只有超过该阈值仍 running 才视为上次进程中断。
    model_download_stale_job_seconds: int = 21600
    # WebSocket 网关。默认关。
    ws_enabled: bool = False
    # SSO Cookie 会话 + CSRF。默认关——只做 cookie 不做 CSRF 是负收益，
    # 所以两者由同一个开关控制。
    cookie_session_enabled: bool = False
    # Cookie 的 Secure 标记。本地 http 调试时必须是 False——
    # Secure 的 cookie 在 http 下**存不住**，表现成「登录成功但下一次请求没身份」。
    # 生产走 https（反代）时置 true。
    cookie_secure: bool = False
    # OAuth 授权码登录 / LDAP 绑定。默认关。
    oauth_login_enabled: bool = False
    ldap_enabled: bool = False
    # OAuth 2.0 授权码登录（通用实现，不绑定某一家 IdP）。
    oauth_authorize_url: str = ""
    oauth_token_url: str = ""
    oauth_userinfo_url: str = ""
    oauth_client_id: str = ""
    oauth_client_secret: str = ""
    oauth_scopes: str = "openid email profile"
    # 回调地址。留空时由 /auth/oauth/start 按请求的 base URL 推导。
    oauth_redirect_uri: str = ""
    oauth_subject_field: str = "sub"
    oauth_email_field: str = "email"
    oauth_name_field: str = "name"
    oauth_default_role: str = "viewer"
    oauth_state_ttl_seconds: int = 600
    # LDAP：URL 形如 ldap://host:389 或 ldaps://host:636。
    ldap_url: str = ""
    # 用户 DN 模板，例如 "uid={username},ou=people,dc=example,dc=com"。
    ldap_user_dn_template: str = ""
    ldap_default_role: str = "viewer"
    ldap_timeout_seconds: float = 5.0
    ldap_email_attribute: str = "mail"
    ldap_name_attribute: str = "cn"
    # ---- 版本信息与更新检查（见 docs/features/operations/version-and-update-check.md）----
    # 构建期注入的版本信息（镜像形态走这条；源码形态留空，会去读 git）。
    app_version: str = ""
    app_commit: str = ""
    app_build_time: str = ""
    # 更新可用性检查。默认关——它会**发外部请求**，不该在没配置时隐式发生。
    update_check_enabled: bool = False
    # 发布源地址：GitHub Releases 的 `latest` 接口，或任何返回
    # {"version": "..."} / {"tag_name": "..."} 的 JSON。
    update_check_url: str = "https://api.github.com/repos/fengjutian/Prism/releases/latest"
    update_check_timeout_seconds: float = 5.0
    # ---- 产物内容索引（见 docs/features/execution/artifact-search.md）----
    # 落盘时把可解析的文本类产物解析成正文并建索引。
    # **默认开**：这个能力是**纯增量**的——它只让搜索多出正文命中，
    # 不改变任何既有命中与响应形状（关掉时搜索行为与加索引前逐字节一致）。
    artifact_index_enabled: bool = True
    # FTS5 全文召回（与子串匹配并存；关掉后退回纯子串）。
    artifact_fts_enabled: bool = True
    # 工具目录（catalog）。默认关——新端点在没开时一律 404。
    tool_catalog_enabled: bool = False

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    def supports_image_input(self, model: str) -> bool:
        capability = self.model_capabilities.get(model)
        return (
            self.model_provider == "openai_compatible"
            and capability is not None
            and capability.vision
            and capability.chat_eligible
        )

    @property
    def system_prompt_limit(self) -> int:
        """Agent.system_prompt 的实际字符上限。

        上限 = min(显式配置, 上下文预算里能给 prompt 的部分)，
        但**不低于 SYSTEM_PROMPT_MIN_CHARS**：否则运维把上下文预算调小之后，
        已经存进去的 prompt 会突然「改不动」（超限的 Agent 连编辑都 422）——
        那是改配置改出来的坏数据。
        """
        return system_prompt_limit_for(self.context_max_chars, self.agent_system_prompt_max_chars)

    @property
    def cors_origin_list(self) -> list[str]:
        return [x.strip() for x in self.cors_origins.split(",") if x.strip()]

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith("postgresql")

    @property
    def is_mysql(self) -> bool:
        """MySQL / MariaDB（驱动可用 mysql+pymysql:// 或 mysql+mysqldb://）。"""
        return self.database_url.startswith("mysql")

    @property
    def oidc_enabled(self) -> bool:
        """三项都配好才算启用 OIDC。"""
        return bool(self.oidc_issuer and self.oidc_audience and self.oidc_jwks_url)

    @property
    def oidc_algorithm_list(self) -> list[str]:
        return [item.strip() for item in self.oidc_algorithms.split(",") if item.strip()]


class _TenantAwareSettings:
    """`settings` 的租户感知代理。

    ## 为什么需要它

    `Settings` 是 **import 时加载一次**的**全局单例**，描述的是「这台机器 / 这个部署」。
    租户级运行时配置（`runtime_settings` 表，界面上改的）是**每个租户一份**的，
    两者语义不同。仓库里有 30 多处 `settings.<白名单键>` 的读取点，
    逐个改成 `runtime_config.get_setting(...)` 既容易漏，又会让读点散落在各处。

    这里用一个代理把「按租户取值」收在**一处**：
    读点写 `settings.context_max_chars` 不变，代理负责在**开关打开**时
    改从租户级覆盖里取值。

    ## 默认关闭时**逐字节等价于**原来的 `Settings`

    `runtime_settings_enabled` 默认关。此时代理对任何属性都直接透传给
    底层的 `Settings` 实例：不查库、不解密、不进缓存，
    也不会因为多一层代理而改变任何现有行为或测试。

    ## 开关打开后

    - 白名单内的键 → 走 `runtime_config.get_setting()`：
      **显式环境变量 > 租户级覆盖 > `Settings` 默认值**。
    - 白名单外的键 → 仍然读 `Settings`（凭据类键不进白名单，见 `runtime_config`）。
    - `system_prompt_limit` 是派生值：两个输入键可能被**分别**覆盖，
      所以按覆盖后的值重新算，而不是读 `Settings` 上的属性。

    ## 为什么不是「在 `Settings` 里加字段」

    跨租户隔离做不到；热生效也做不到。见 `app/core/runtime_config.py` 的模块说明。
    """

    __slots__ = ("_inner",)

    def __init__(self, inner: Settings) -> None:
        # 用 object.__setattr__：本类把 __setattr__ 转发给底层 Settings，
        # 而 _inner 是自己的 slot，不能走转发。
        object.__setattr__(self, "_inner", inner)

    @property
    def raw(self) -> Settings:
        """底层那个 `Settings` 实例（**绕过**租户层）。

        `runtime_config.settings_value()` 读的是「环境变量 / 默认值」这一层，
        必须走这里：若它读代理，就会形成
        代理 → get_setting → resolve → settings_value → 代理 的无限递归。
        """
        return self._inner

    def _runtime_enabled(self) -> bool:
        """运行时配置管理是否开启（默认关）。

        直接读底层实例，不走 `runtime_config.enabled()`：
        那会绕回代理自身。
        """
        return bool(self._inner.runtime_settings_enabled)

    def __getattr__(self, name: str) -> Any:
        # 只在常规属性查找失败时才会走到这里。
        inner = object.__getattribute__(self, "_inner")
        if name.startswith("_"):
            # pydantic 内部属性（`__pydantic_fields_set__` 等）透传给底层实例：
            # 测试要靠它记录「这个字段被显式设过」。
            return getattr(inner, name)
        if not self._runtime_enabled():
            # 开关关闭：与直接读 Settings 完全一致。
            return getattr(inner, name)
        if name == "system_prompt_limit":
            # 派生值：按**覆盖后**的两个输入键重算。
            return system_prompt_limit_for(
                self.context_max_chars,  # type: ignore[attr-defined]
                self.agent_system_prompt_max_chars,  # type: ignore[attr-defined]
            )
        try:
            runtime_config = _load_runtime_config()
        except Exception:
            return getattr(inner, name)
        get_setting = getattr(runtime_config, "get_setting", None)
        whitelist = getattr(runtime_config, "WHITELIST", {})
        # `get_setting` 为 None 说明读取层模块正在导入中（部分初始化），
        # 这时它自己也正要用 settings —— 不能反过来依赖它。
        if get_setting is None or name not in whitelist:
            return getattr(inner, name)
        try:
            return get_setting(name, default=getattr(inner, name))
        except Exception:
            # 读取层不可用（表还没迁移、库连不上……）时退回默认值：
            # 配置取不到不该让整个请求 500。
            logging.getLogger(__name__).warning(
                "读取租户级运行时配置 %r 失败，回退到 Settings 默认值", name, exc_info=True
            )
            return getattr(inner, name)

    def __setattr__(self, name: str, value: Any) -> None:
        # 转发到底层：测试用 monkeypatch.setattr(settings, ...) 改配置时，
        # 改的必须是真正生效的那份。
        setattr(self._inner, name, value)

    def __dir__(self) -> list[str]:
        return dir(self._inner)


settings = _TenantAwareSettings(Settings())
