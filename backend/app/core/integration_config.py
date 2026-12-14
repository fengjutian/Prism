"""Configuration models for external integrations."""

from pydantic import BaseModel, Field


class McpServerConfig(BaseModel):
    """一个 MCP 服务器的启动方式。

    注意：MCP 服务器**只能**在这里配置（环境变量），不能通过 API 注册。
    否则拥有 write:tools 的管理员就能借「注册工具」执行任意二进制。
    数据库里的 ToolDefinition 只通过 `config.server` 引用这里的名字。

    两种传输：

    - **stdio**（默认）：填 `command`（+ `args` / `env`），客户端起一个子进程；
    - **streamable-http**：填 `url`（+ `headers`），客户端发 HTTP 请求，
      不在宿主机上起任何进程。

    两者**至少要有一个**：`command` 与 `url` 都为空是配错了，由服务层拒绝。
    """

    command: str = ""
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    timeout_seconds: float = 10.0
    # streamable-http 传输的地址；非空即走 http
    url: str = ""
    # streamable-http 的请求头（鉴权等）。与 `env` 一样属于凭据：
    # 列表接口只列**名**，不列值。
    headers: dict[str, str] = Field(default_factory=dict)


class ConnectorOAuthClient(BaseModel):
    """平台超管为某个连接器注册的 OAuth 应用（一个部署一个应用）。

    授权端点 / 令牌端点 / scope 来自**目录**（随代码发布）；这里只放凭据，
    所以它和 `MCP_SERVERS` 同属「运维配置」，不进数据库、不给租户侧接口写。
    """

    client_id: str = ""
    client_secret: str = ""


class ProviderConfig(BaseModel):
    """一个上游的连接信息（运维配置，不进数据库）。

    密钥在这里是**明文**：它只来自环境变量，没有任何 API 能写入它。
    与 MCP 的立场一致——拥有 write:tools 的管理员能注册工具（等于执行任意二进制），
    如果凭据也能通过 API 写，那平台就等于把上游账号交出去了。
    """

    # openai_compatible / ollama / mock
    kind: str = "openai_compatible"
    base_url: str = ""
    api_key: str = ""
    # 这个上游自己的超时；不填则沿用全局 MODEL_TIMEOUT_SECONDS
    timeout_seconds: float | None = None
    # 这个上游的默认模型名；路由规则里没写 model 时用它
    model: str = ""


class FallbackConfig(BaseModel):
    """候选链上的一级备选。"""

    provider: str
    model: str = ""


class RouteConfig(BaseModel):
    """一条路由规则：逻辑模型 id → 上游。"""

    # 精确 id 或尾部通配 prefix*；`*` 表示默认
    match: str = "*"
    provider: str
    # 上游真实模型名；省略则把逻辑 id 原样透传
    model: str = ""
    fallbacks: list[FallbackConfig] = Field(default_factory=list)
