from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.prompt_defaults import DEFAULT_SYSTEM_PROMPT
from app.core.tenancy import current_tenant
from app.db.session import Base

# TEXT / JSON 列的 server_default 一律写成 `text("('字面量')")`。
#
# MySQL 只允许 BLOB/TEXT/JSON 用「表达式」作默认值，即使值是字面量：
# `DEFAULT ('[]')` 合法，`DEFAULT '[]'` 报 1101（MySQL 8.0.13+ 才支持表达式默认值）。
# SQLite 与 PostgreSQL 同样接受括号表达式，所以三种后端共用同一种写法；
# 迁移脚本里的同一批列也保持这个形式（tests/platform/test_mysql_dialect.py 会校验）。


def now_utc():
    return datetime.now(UTC)


class TenantScoped(Base):
    """所有带租户的模型的抽象基类。

    用**抽象映射基类**而不是 mixin，是为了让 `with_loader_criteria` 精确地只作用于
    「有租户的实体」。如果把 `Base` 传进去，Tenant 这类全局表也会被纳入，而条件函数
    返回 None 时 SQLAlchemy 生成的是 `WHERE NULL`——那会把表整个滤空。
    """

    __abstract__ = True

    tenant_id: Mapped[str] = mapped_column(String(36), default=current_tenant, nullable=False, index=True)


class Agent(TenantScoped):
    __tablename__ = "agents"
    mcp_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    memory_policy: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    system_prompt: Mapped[str] = mapped_column(Text, default=DEFAULT_SYSTEM_PROMPT)
    model: Mapped[str] = mapped_column(String(120), default="gpt-4o-mini")
    # 引用的 Skill 名称列表。刻意用名称而不是外键：
    # 运行时按名称解析、缺失或停用就跳过，避免改了技能就把历史 Agent 卡住。
    # 代价是重命名技能会断引用，因此创建/更新时会校验名称必须存在。
    skill_names: Mapped[list] = mapped_column(JSON, default=list)
    default_knowledge_base_ids: Mapped[list] = mapped_column(
        JSON, nullable=False, default=list, server_default=text("('[]')")
    )
    # 该 Agent 允许引用的 Secret 名称（V0.4）。
    # 刻意**不进版本快照**：凭据授权和工具授权一样，回滚不该把它带回旧状态。
    secret_names: Mapped[list] = mapped_column(JSON, default=list)
    # 专家元数据：创建 Agent 时由模板带进来的「欢迎语」与「快捷提示」。
    # 两者都只影响**界面呈现**，不影响执行语义，因此**不进版本快照**——
    # 回滚配置不该把用户后来改过的欢迎语一起带走（同 secret_names 的道理）。
    # welcome_message: 单条文本，聊天页空态展示。
    # quick_prompts: 形如 [{"title": str, "prompt": str, "icon": str, "color": str}]，
    #   聊天页渲染成可点的起始问题。默认空列表（没有快捷提示的普通 Agent）。
    welcome_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    # nullable=False + server_default="[]"：与迁移里建的列一致
    # （迁移与模型漂移会被 test_migrations 抓出来）。
    quick_prompts: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default=text("('[]')"))
    # 语义缓存开关（按 Agent opt-in，默认关）。运行时只对「无工具、无记忆、
    # 无附件、无图片」的确定性问答读写缓存；见 services/agents/semantic_cache.py。
    semantic_cache_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    directory_guard_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    local_directory_access: Mapped[str] = mapped_column(
        String(12), nullable=False, default="deny", server_default="deny"
    )
    local_directory_grant_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 资源级授权（ABAC）用的属性：归属人 + 自由标签。
    # owner_id 在创建时写成 principal.user_id（没有登录人时退化为 key_id），
    # 之后只能由平台超管改；labels 是任意字符串键值，交给 ABAC 规则匹配。
    owner_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    labels: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default=text("('{}')"))
    # 数据分级上限（V0.5）：该 Agent 允许处理的最严级别，超过即拒绝本次运行。
    # 默认 L4（不限制）——分级是叠加维度，不配置就不改变现有行为。
    # 见 services/governance/sensitivity.py 与 docs/features/governance/information-confidentiality.md。
    sensitivity_cap: Mapped[str] = mapped_column(String(2), nullable=False, default="L4", server_default="L4")
    # 自定义头像：文件在 StorageBackend 里，库里只存 key 与内容指纹。
    # 没有头像时前端回退到按 agent.id 生成的 DiceBear 图。
    avatar_key: Mapped[str | None] = mapped_column(String(300), nullable=True)
    avatar_content_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    avatar_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    avatar_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # MBTI 人设代码（V1.2 补齐）：创建 Agent 时人设被**烘进 system_prompt**，
    # 运行中就改不了了。这里存「当前人设代码」，运行时按它叠加渲染——
    # **不改写 system_prompt 本身**（那是用户手写的提示词，人设是叠加层）。
    # 为空 = 无人设（绝大多数 Agent），此时运行时行为与从前逐字节一致。
    persona_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # 该 Agent 绑定的工具名列表（工具目录 catalog 应用后的结果）。
    # 与 skill_names 同构：按名称引用、缺失即跳过，**刻意不用外键**，
    # 避免删工具就把老 Agent 卡死。与 skill_names 一样不进版本快照。
    tool_names: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default=text("('[]')"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)
    conversations: Mapped[list["Conversation"]] = relationship(
        back_populates="agent", cascade="all, delete-orphan"
    )
    versions: Mapped[list["AgentVersion"]] = relationship(back_populates="agent", cascade="all, delete-orphan")


class AgentVersion(TenantScoped):
    """Agent 的一次配置快照。

    **快照只装「回滚会改的字段」**：name / description / system_prompt /
    model / skill_names。工具授权不在里面——回滚不该去动别人后来新建的
    策略规则（见 docs/features/agents/agent-versions.md §2.1）。

    `version` 在单个 Agent 内单调递增。`source` 区分自动存档（每次保存后）
    与手动存档（用户主动存的里程碑）。`changed` 记这一版相对上一版改了哪些
    字段，让版本列表读起来像变更日志。
    """

    __tablename__ = "agent_versions"
    __table_args__ = (UniqueConstraint("agent_id", "version", name="uq_agent_versions_agent_version"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    source: Mapped[str] = mapped_column(String(16), default="auto", server_default="auto")
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    changed: Mapped[list] = mapped_column(JSON, default=list)
    created_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    agent: Mapped["Agent"] = relationship(back_populates="versions")


class AgentRelease(TenantScoped):
    """Agent 的一次发布（V0.4）。

    版本（`AgentVersion`）回答「配置改过哪些点」，发布回答**「现在线上跑的是哪一版」**。
    没有它的时候，改完 Agent 立即全量生效，回滚只能靠人肉改回去。

    通道模型刻意只有两条，而不是任意权重表：

    - `stable`：全量。同一 Agent 至多一条；
    - `canary`：按 `traffic_percent` 抽一部分流量。同一 Agent 至多一条。

    灰度按 **conversation_id 的稳定哈希**分流，所以同一会话不会在两条发布之间来回跳——
    否则同一段对话里模型会突然换人，上下文与行为都会错乱。
    """

    __tablename__ = "agent_releases"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    agent_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    version_id: Mapped[str] = mapped_column(String(36), nullable=False)
    # 冗余版本号：版本行被自动清理后，发布记录仍然可读
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    channel: Mapped[str] = mapped_column(String(16), nullable=False, default="stable")
    # 只对 canary 有意义：抽多少百分比。stable 恒为隐式 100 - canary。
    traffic_percent: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # 发布时的配置快照：之后改 Agent 或版本被清理，都不影响线上行为
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    published_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class Secret(TenantScoped):
    """加密保存的凭据（V0.4）。

    只存密文：密钥来自 `SECRETS_KEY`，**不在库里**。没配密钥时禁止写入，
    也不做「明文降级」——那会让一次部署疏忽变成永久泄露。

    名称在租户内唯一；同一名称再写一次就是轮换，`updated_at` 即轮换时间。
    """

    __tablename__ = "secrets"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_secrets_tenant_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # base64(nonce) + "." + base64(ciphertext)，AAD 绑定 tenant/name，
    # 防止把 A 租户的密文搬到 B 租户的同名条目下还能解开。
    ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    key_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class Conversation(TenantScoped):
    __tablename__ = "conversations"
    # 会话列表是「租户内按 updated_at 倒序」的热查询，靠单列 tenant_id 索引
    # 只能过滤不能排序，数据量一大就是 filesort。
    __table_args__ = (Index("ix_conversations_tenant_updated", "tenant_id", "updated_at"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200), default="New conversation")
    # ask / plan / craft：控制该会话里模型能看到哪些工具（见 services/conversations/conversation_modes.py）
    mode: Mapped[str] = mapped_column(String(16), default="craft", server_default="craft")
    # 会话级模型覆盖：空表示跟随 Agent（含发布快照）的模型。
    # 只在**发送时**读取，不改 Agent 本身——一次切换不该影响同 Agent 的其他会话。
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # 会话绑定的知识库。每轮按用户输入检索一次并注入 system prompt（见
    # services/conversations/conversation_knowledge.py）；不绑定时这里是空列表，注入逻辑整体跳过。
    knowledge_base_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    knowledge_filters: Mapped[dict[str, str]] = mapped_column(
        JSON, nullable=False, default=dict, server_default=text("('{}')")
    )
    # 会话级待办清单（V0.6）：`write_todos` 写入，每轮注入 system prompt。
    # 放在会话而不是 Run 上：长任务常常跨多次运行（审批续跑、用户追问），
    # 挂在单次运行上会在续跑时丢掉计划。
    todos: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default=text("('[]')"))
    # 历史过长时的摘要，以及已经被摘要覆盖的消息条数（避免重复摘要、重复花钱）
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_message_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # 团队会话（V0.4）：非空表示这个会话由某个团队协调，运行时注入成员清单，
    # 且 spawn_subagent 只能派给该团队成员。
    team_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # 会话的数据级别（V0.5）：取历史消息附件与本轮检索片段的最严者，**只升不降**。
    # 它决定这次运行的外发上限：会话一旦碰过 L3，后续请求就不能再发给只允许 L2 的供应商。
    sensitivity: Mapped[str] = mapped_column(String(2), nullable=False, default="L1", server_default="L1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)
    agent: Mapped[Agent] = relationship(back_populates="conversations")
    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan", order_by="Message.created_at"
    )


class Workflow(TenantScoped):
    """工作流定义（V1.0）：一份可校验、可版本化的节点图。

    与 `WorkflowExecution` 的分工：这张表存**声明**（做什么），
    `workflow_executions.payload.spec` 存**快照**（这次跑的到底是哪一版）。
    改了定义不会影响在跑的实例——这是排查「昨天还好好的」的前提。
    """

    __tablename__ = "workflows"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # DSL 原文：nodes / edges / output。校验失败的定义不允许落库。
    spec: Mapped[dict] = mapped_column(JSON, default=dict)
    # 每次更新 +1。执行记录靠这个字段指认「跑的是第几版」。
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class WorkflowExecution(TenantScoped):
    """一次持久化工作流执行（V0.4）。

    目的只有一个：让「运行一次 Agent」不再绑在 HTTP 进程上。进程崩了，
    执行记录还停在某个 step 上，可以直接续跑。

    **不记录模型消息**：真正的会话/消息仍在 `messages` 表里，这里只记
    「走到哪一步、输入是什么、输出是什么」。工作流是编排层，不是数据层。

    两种 `kind` 共用这张表：

    - `agent_run`：线性三步（prepare / respond / finish），见 `workflows/execution.py`；
    - `workflow_run`：节点图，进度在 `current_node` + `node_outputs`，
      见 `workflows/graph.py`。
    """

    __tablename__ = "workflow_executions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    # agent_run（线性）/ workflow_run（节点图）
    kind: Mapped[str] = mapped_column(String(40), nullable=False, default="agent_run")
    # pending | running | waiting_approval | succeeded | failed
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", index=True)
    # 已完成的步数：线性流程是 0..len(STEPS)，节点图是已完成（含跳过）的节点数
    step: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # workflow_run 专用：定义 id、正在执行的节点、每个节点的产出。
    workflow_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    current_node: Mapped[str | None] = mapped_column(String(80), nullable=True)
    node_outputs: Mapped[dict] = mapped_column(JSON, default=dict)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    output: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Team(TenantScoped):
    """多 Agent 协作的「团队」（V0.4）。

    一个团队 = 一个协调者 Agent（supervisor）+ 若干成员 Agent。
    它**不复制 Agent 配置**，只记录「谁可以派给谁」与每个成员的角色说明——
    成员改了自己的提示词，团队下一次派发自然生效。

    为什么不做成「独立的工作流引擎」：现有子代理已经能派生完整子运行，
    团队只需要补两件事——**成员边界**与**给协调者的成员清单**。
    """

    __tablename__ = "teams"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_teams_tenant_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    # 协调者：团队会话就是和它对话，它通过 spawn_subagent 派活
    supervisor_agent_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    created_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class TeamMember(TenantScoped):
    """团队成员：一个 Agent + 一句「它擅长什么」。

    角色说明会进协调者的系统提示词——没有它，协调者只能看到一堆 Agent 名字，
    派活全靠猜。
    """

    __tablename__ = "team_members"
    __table_args__ = (UniqueConstraint("team_id", "agent_id", name="uq_team_members_agent"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    team_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    agent_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(120), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class KnowledgeBase(TenantScoped):
    """知识库：一组文档，按各自的分块做检索。"""

    __tablename__ = "knowledge_bases"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    # 记录了建库时用的向量实现：换实现必须重建索引，否则维度对不上
    embedding_model: Mapped[str] = mapped_column(String(60), default="local-hash-v1")
    # 读取门：为空表示所有 Agent 可读；非空则只有列出的 Agent 能通过工具检索。
    # 注意它限制的是**模型侧**访问，租户成员在界面上仍能看到全部知识库。
    allowed_agent_ids: Mapped[list] = mapped_column(JSON, default=list, server_default=text("('[]')"))
    chunk_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # 同 Agent：资源级授权用的归属人与标签。
    owner_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    labels: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default=text("('{}')"))
    # 系统库标记：产物内容索引用的那个「每租户一个」的知识库不能出现在
    # 用户的知识库列表里（它装的是产物，不是用户上传的文档）。
    # 标了 is_system 的库在列表接口里被过滤掉，但检索照常走。
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    # 库级默认级别（V0.5）：其下未显式打标的文档继承它（见 services/governance/sensitivity.py）。
    sensitivity: Mapped[str] = mapped_column(String(2), nullable=False, default="L1", server_default="L1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class KnowledgeFolder(TenantScoped):
    __tablename__ = "knowledge_folders"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    knowledge_base_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    path: Mapped[str] = mapped_column(String(1024), nullable=False)


class KnowledgeDocument(TenantScoped):
    __tablename__ = "knowledge_documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    knowledge_base_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    folder_path: Mapped[str] = mapped_column(String(1024), nullable=False, default="", server_default="")
    category: Mapped[str] = mapped_column(String(120), nullable=False, default="", server_default="")
    source: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    editable_text: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    sync_source_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    sync_relative_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    sync_digest: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    # ---- 原件保留（KNOWLEDGE_KEEP_ORIGINALS，默认关）----
    # 空 key = 没有保留。原件存的是**上传的原始字节**，与 content（解析后的文本）
    # 分开：原件用来重新解析/下载核对，content 才是给检索用的。
    original_key: Mapped[str] = mapped_column(String(1024), nullable=False, default="", server_default="")
    original_name: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")
    original_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    original_sha256: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    chunk_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # 索引状态：pending（排队中）/ ready（可检索）/ failed（失败，错误见 index_error）。
    # 文档先建、索引后补，所以「已入库」和「可检索」是两件事。
    index_status: Mapped[str] = mapped_column(
        String(20), default="pending", server_default="pending", nullable=False
    )
    index_error: Mapped[str] = mapped_column(Text, default="", server_default=text("('')"))
    update_status: Mapped[str] = mapped_column(String(20), nullable=False, default="", server_default="")
    update_error: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default=text("('')"))

    @property
    def has_original(self) -> bool:
        """有没有保留原件（DTO 直接读这个属性）。"""
        return bool(self.original_key)

    # 文档级数据级别（V0.5）。source 记录它是怎么来的：
    # manual（人工标注）/ inherited（继承知识库）/ policy（按租户默认）。
    # 检索与注入按 max(文档级别, 知识库级别) 判定，避免「库里先标 L3、文档后标 L1」漏判。
    sensitivity: Mapped[str] = mapped_column(String(2), nullable=False, default="L1", server_default="L1")
    sensitivity_source: Mapped[str] = mapped_column(
        String(12), nullable=False, default="inherited", server_default="inherited"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class IndexJob(TenantScoped):
    """知识库索引任务：解析 → 切块 → 向量化 → 落库，后台执行。

    任务本身持久化在库里：进程重启后没做完的任务还在（pending），
    下一次轮询会接着做。原件放在暂存目录，处理完即删——
    库里只留文本，不留原始文件。
    """

    __tablename__ = "index_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    knowledge_base_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[str] = mapped_column(ForeignKey("knowledge_documents.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(200), nullable=False)
    # pending / running / succeeded / failed
    status: Mapped[str] = mapped_column(
        String(20), default="pending", server_default="pending", nullable=False, index=True
    )
    error: Mapped[str] = mapped_column(Text, default="", server_default=text("('')"))
    chunk_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # 已经尝试过几次——重试次数与失败原因一起留着，便于判断是不是稳定失败
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # 暂存的原始文件路径（相对暂存根目录）；纯文本导入时为空
    source_path: Mapped[str] = mapped_column(String(500), default="", server_default="")
    pending_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class KnowledgeChunk(TenantScoped):
    """检索单元。embedding 以 JSON 数组存，维度由建库时的实现决定。"""

    __tablename__ = "knowledge_chunks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    knowledge_base_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[str] = mapped_column(ForeignKey("knowledge_documents.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list] = mapped_column(JSON, default=list)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class KnowledgeChunkTerm(TenantScoped):
    __tablename__ = "knowledge_chunk_terms"
    __table_args__ = (Index("ix_knowledge_chunk_terms_lookup", "tenant_id", "knowledge_base_id", "term"),)

    chunk_id: Mapped[str] = mapped_column(ForeignKey("knowledge_chunks.id", ondelete="CASCADE"), primary_key=True)
    term: Mapped[str] = mapped_column(String(64), primary_key=True)
    knowledge_base_id: Mapped[str] = mapped_column(String(36), nullable=False)


class KnowledgeChunkVectorBucket(TenantScoped):
    __tablename__ = "knowledge_chunk_vector_buckets"
    __table_args__ = (
        Index("ix_knowledge_chunk_vector_buckets_lookup", "tenant_id", "knowledge_base_id", "bucket"),
    )

    chunk_id: Mapped[str] = mapped_column(ForeignKey("knowledge_chunks.id", ondelete="CASCADE"), primary_key=True)
    bucket: Mapped[int] = mapped_column(Integer, primary_key=True)
    knowledge_base_id: Mapped[str] = mapped_column(String(36), nullable=False)


class ChannelLink(TenantScoped):
    """外部用户与会话的绑定：同一个人在同一个渠道里始终落在同一个会话。

    唯一约束保证并发下不会给同一个人建出两个会话。
    """

    __tablename__ = "channel_links"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "agent_id",
            "channel",
            "external_user_id",
            name="uq_channel_links_target",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(40), nullable=False, default="webhook")
    external_user_id: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    conversation_id: Mapped[str] = mapped_column(String(36), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class Channel(TenantScoped):
    """一个 IM 渠道实例（钉钉 / 企业微信 / 微信公众号）。

    与 `ChannelLink` 的分工：`Channel` 是**平台接入配置**（凭据、启用状态），
    `ChannelLink` 是**外部用户与会话的绑定**。同一 Agent 可以接多个渠道实例，
    会话归属按「渠道实例」隔离——两个钉钉组织里恰好同名的用户不该共享上下文。

    `config_json` 里的敏感字段（secret / token / EncodingAESKey）是 AES-GCM 密文，
    与 Secret 用同一把 `SECRETS_KEY`；读接口永远只返回非敏感字段。
    """

    __tablename__ = "channels"
    __table_args__ = (UniqueConstraint("tenant_id", "agent_id", "name", name="uq_channels_agent_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), nullable=False, index=True)
    # dingtalk / wecom / wechat
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    config_json: Mapped[str] = mapped_column(Text, default="{}", server_default=text("('{}')"))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class ChannelEvent(TenantScoped):
    """入站事件去重与投递状态。

    平台会重试（微信 5 秒未回、钉钉网络抖动），没有这张表同一条消息就会跑两次
    Agent、发两次回复。`(tenant_id, channel_id, event_id)` 唯一约束把「重复」
    变成一次数据库冲突——先写进来再处理，而不是处理完再记。

    状态：received（已收，等待处理）/ succeeded / failed / delivery_failed。
    error 只放安全摘要，不放消息正文，也不放带 access_token 的 URL。
    """

    __tablename__ = "channel_events"
    __table_args__ = (UniqueConstraint("tenant_id", "channel_id", "event_id", name="uq_channel_events_event"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    channel_id: Mapped[str] = mapped_column(
        ForeignKey("channels.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_id: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default="received", server_default="received", nullable=False, index=True
    )
    conversation_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    error: Mapped[str] = mapped_column(Text, default="", server_default=text("('')"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class Memory(TenantScoped):
    """长期记忆：跨会话保留的事实、偏好与约定。

    agent_id 为空表示租户级记忆（所有 Agent 可见）；否则只对该 Agent 生效。
    """

    __tablename__ = "memories"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    agent_id: Mapped[str | None] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), nullable=True, index=True
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    # 记忆级别（V0.5）：从来源会话提炼时继承会话级别，人工新增按默认级别。
    sensitivity: Mapped[str] = mapped_column(String(2), nullable=False, default="L1", server_default="L1")
    source_conversation_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class MemoryAnnotation(TenantScoped):
    """记忆的宿主标注：事实本身在 prism_memory 的 AtomCard 里。

    只放本产品才关心的字段（密级 / 标签 / 来源会话 / 归属 Agent）。
    主键就是 AtomCard.id，所以「一条记忆」在两个库里是同一个 id。
    """

    __tablename__ = "memory_annotations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    agent_id: Mapped[str | None] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), nullable=True, index=True
    )
    tags: Mapped[list] = mapped_column(JSON, default=list)
    sensitivity: Mapped[str] = mapped_column(String(2), nullable=False, default="L1", server_default="L1")
    source_conversation_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)


class MemoryToken(TenantScoped):
    """给终端（Claude Code / Cursor / DSH）接入 MCP 用的窄凭据。

    只对 ``/api/v1/mcp/memory`` 生效，权限按 ``read_only`` 收窄；
    与 API Key 不同，它不代表某个人，只代表「某个终端」。
    """

    __tablename__ = "memory_tokens"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    token_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    read_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ConnectorInstance(TenantScoped):
    """一条具体的连接器连接（用户在控制台点「连接」之后落下的那一行）。

    两种作用域（见 docs/features/integrations/connectors.md §4.2）：

    - ``scope="personal"``：凭证归 ``owner_user_id`` 一个人，cron / 团队运行
      按 Agent 所有者解析；
    - ``scope="tenant"``：管理员代表公司授权，全租户可用。

    凭证**只存密文**（AES-256-GCM，AAD 绑 ``tenant_id + instance id``），
    与 ``Secret`` 是两套东西：Secret 会以 ``{{secret:NAME}}`` 进模型可见的工具参数，
    连接器凭证是传输层凭据，永远不进模型上下文。
    """

    __tablename__ = "connector_instances"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_connector_instances_tenant_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    # personal / tenant
    scope: Mapped[str] = mapped_column(String(16), nullable=False, default="personal", server_default="personal")
    # scope=personal 时必填：凭证归属人
    owner_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # 谁建的（tenant 共享实例里等于「谁授权了公司账号」）
    created_by: Mapped[str] = mapped_column(String(36), nullable=False, default="")
    # 目录里的 kind，如 "github"
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # oauth2 / api_key / personal_token
    auth_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    # connected / needs_auth / expired / error
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="connected", server_default="connected"
    )
    # AES-256-GCM 密文（base64），见 services/connectors/instances.py
    credentials_ct: Mapped[str] = mapped_column(Text, nullable=False, default="")
    scopes: Mapped[list] = mapped_column(JSON, default=list)
    # 连接器级工具白名单（远程工具名，如 "create_issue"）。空 = 不限制。
    # 同步工具时按它过滤：不在名单里的工具不会进 tool_definitions。
    allowed_tools: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default=text("('[]')"))
    # 只允许这些 Agent 使用（agents.id）。空 = 该作用域内所有 Agent。
    # 执行期在 parse → 权限判定之后检查，越权按 403 处理。
    allowed_agent_ids: Mapped[list] = mapped_column(
        JSON, nullable=False, default=list, server_default=text("('[]')")
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class CronJob(TenantScoped):
    """定时任务：按 cron 表达式周期性让某个 Agent 跑一次提示词。

    `next_run_at` 是**预先算好**的下次触发时间：调度器先把命中任务的
    next_run_at 推进并提交，再去执行，避免同一条任务在一次 tick 里被重复触发。
    """

    __tablename__ = "cron_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), index=True)
    # 为空时每次执行新建会话，避免长期堆在一个会话里
    conversation_id: Mapped[str | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(120), default="scheduled job")
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    # 标准 5 段 cron（分 时 日 月 周），UTC 解释
    schedule: Mapped[str] = mapped_column(String(120), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class ApprovalFlow(TenantScoped):
    """一条串行审批链。

    工具或策略引用它之后，一次工具调用要按顺序经过每一步审批才算通过。
    步骤在审批实例创建时会**快照**到 `ToolApproval.steps`，因此改流程
    不会影响已经在等审批的运行。
    """

    __tablename__ = "approval_flows"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_approval_flows_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class ApprovalFlowStep(TenantScoped):
    """审批链的一步。

    `required_roles` / `required_user_ids` 都为空 = 任何有 `write:agents`
    权限的人都能批；两者同时给出时满足其一即可。
    """

    __tablename__ = "approval_flow_steps"
    __table_args__ = (UniqueConstraint("tenant_id", "flow_id", "seq", name="uq_approval_flow_steps_seq"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    flow_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    # 从 1 开始
    seq: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    title: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    required_roles: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default=text("('[]')"))
    required_user_ids: Mapped[list] = mapped_column(
        JSON, nullable=False, default=list, server_default=text("('[]')")
    )


class ToolApproval(TenantScoped):
    """待人工审批的工具调用（HITL）。

    记录模型想调用的工具与参数；批准后由审批端点执行并续跑原运行，
    拒绝则把「被拒绝」作为工具结果回灌给模型，让它自行收尾。

    多级审批时 `steps` 是创建这一刻的流程快照，
    `current_step` 是**下一步**的下标（0 表示还在第一步）。
    """

    __tablename__ = "tool_approvals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    run_id: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    invocation_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    agent_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    conversation_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    tool_name: Mapped[str] = mapped_column(String(120), nullable=False)
    # 模型这一批 tool_calls 里对应的调用 id，续跑时靠它精确匹配
    call_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    arguments: Mapped[dict] = mapped_column(JSON, default=dict)
    # 创建时引用的流程（流程后来被改/删不影响本实例）
    flow_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # [{"seq":1,"title":"主管","required_roles":["admin"],"required_user_ids":[]}, ...]
    steps: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default=text("('[]')"))
    current_step: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # pending / approved / rejected / expired
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    decided_by: Mapped[str | None] = mapped_column(String(60), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 超时时间；为空表示永不超时（APPROVAL_TTL_SECONDS=0）
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)

    @property
    def total_steps(self) -> int:
        return max(1, len(self.steps or []))

    @property
    def current_step_title(self) -> str | None:
        steps = self.steps or []
        if not steps:
            return "人工审批"
        index = min(max(int(self.current_step or 0), 0), len(steps) - 1)
        return steps[index].get("title") or "人工审批"


class ToolApprovalDecision(TenantScoped):
    """一次审批实例里的每一步结论。

    `(approval_id, step)` 唯一：同一步只能有一个结论（批准 / 拒绝 / 超时）。
    """

    __tablename__ = "tool_approval_decisions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "approval_id", "step", name="uq_tool_approval_decisions_step"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    approval_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    # 从 1 开始，对应 steps 里的 seq
    step: Mapped[int] = mapped_column(Integer, nullable=False)
    actor: Mapped[str] = mapped_column(String(80), nullable=False)
    # approved / rejected / expired
    decision: Mapped[str] = mapped_column(String(20), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class Message(TenantScoped):
    __tablename__ = "messages"
    # 消息列表按会话分页并 ORDER BY created_at：单列 conversation_id 索引
    # 能定位分区但排序仍要额外 sort，长会话翻页成本随消息数增长。
    __table_args__ = (Index("ix_messages_conversation_created", "conversation_id", "created_at"),)
    citations: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default=text("('[]')"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class MessageAttachment(TenantScoped):
    """聊天附件：上传时解析成纯文本，发消息时挂到那条消息上。

    只存**解析后的文本**，不存原始文件——原始文件由用户自己留着，
    平台没有二次提供下载的必要（那会变成一个文件托管服务）。

    `message_id` 可空：附件先上传、消息后发，中间这段时间它是"待发送"状态。
    """

    __tablename__ = "message_attachments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    message_id: Mapped[str | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL"), nullable=True, index=True
    )
    filename: Mapped[str] = mapped_column(String(200), nullable=False)
    bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    chars: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class Run(TenantScoped):
    """一次 Agent 运行的主体记录。

    run_id 就是这张表的主键；此前它只存在于日志里，现在可以按 id 回溯整条链路。
    """

    __tablename__ = "runs"
    # 运行列表既按 status 过滤、又按 started_at 排序，两者都带租户前缀。
    __table_args__ = (
        Index("ix_runs_tenant_started", "tenant_id", "started_at"),
        Index("ix_runs_tenant_status", "tenant_id", "status"),
    )
    knowledge_citations: Mapped[list] = mapped_column(
        JSON, nullable=False, default=list, server_default=text("('[]')")
    )
    knowledge_filters: Mapped[dict[str, str]] = mapped_column(
        JSON, nullable=False, default=dict, server_default=text("('{}')")
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    agent_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    conversation_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # 子运行来自哪次父运行（`spawn_subagent` 派生）。为空表示顶层运行。
    # 子运行暂停时父运行也暂停在同一次调用上，续跑要按这条链逐层往上走。
    parent_run_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    # 发起这次运行的 API Key，用于配额统计与追责
    key_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running")
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # 这次运行实际生效的发布版本（V0.4）。为空表示没有发布、用的是 Agent 当前配置。
    release_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    iterations: Mapped[int] = mapped_column(Integer, default=0)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    prompt_chars: Mapped[int] = mapped_column(Integer, default=0)
    answer_chars: Mapped[int] = mapped_column(Integer, default=0)
    # 模型上报的 token 数。None 表示「模型没有上报」——和「上报为 0」不是一回事，
    # 报表里要能区分开，否则会把缺数据当成真的没消耗。
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 实际服务这次运行的上游 id（AI 网关）。与 `model` 分开记：`model` 是
    # **逻辑**模型 id（报表口径不变），provider_id 是这次实际打到谁。
    # 换路由不会污染历史报表；改路由之前的历史行为空，报表要能显示「未知上游」。
    provider_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # token 的来源：reported（模型上报）/ reserved（模型没上报，按预留额记账）。
    # 区分开的理由是「没上报」必须能被看出来，不能混进真实计量里。
    usage_source: Mapped[str | None] = mapped_column(String(20), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 等待人工审批时的检查点：模型消息列表 + 轮次。
    # 审批通过后从这里续跑同一个 run，而不是另起一次运行。
    checkpoint: Mapped[list | None] = mapped_column(JSON, nullable=True)
    checkpoint_iteration: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RunEvent(TenantScoped):
    """运行过程中的事件流（追加写，不修改）。

    不建到 runs 的外键：与审计同一思路，事件记录的寿命不依赖业务数据的生命周期。
    """

    __tablename__ = "run_events"

    # 断线续传每 0.2s 查一次「run_id 相同且 seq > 游标」，只有 run_id 单列索引时
    # 每次都要把该运行的全部事件取出再过滤。复合索引让这条查询同时吃到过滤与有序。
    __table_args__ = (Index("ix_run_events_run_seq", "run_id", "seq"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    run_id: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class Skill(TenantScoped):
    """可复用的指令包。

    一个 Skill 就是一段被命名的「行为约定」，可以被多个 Agent 引用。
    注入点只有一处：拼上下文时并入 system prompt，因此同样受上下文预算约束。
    """

    __tablename__ = "skills"
    # 名称在租户内唯一：不同租户可以各自拥有同名技能
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_skills_tenant_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    instructions: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # 来源标记：空 = 手工创建或单文件导入；"hub:<entry_id>" = 从市场装的技能包；
    # "builtin:<name>" = 平台内置技能（随代码发布，重启会重新播种）。
    # 用来区分「这个技能能不能被技能包管理」——只有 hub: 的能从市场上卸载。
    package_source: Mapped[str] = mapped_column(String(120), default="")
    # 资源文件目录（相对 artifact 根目录）。空 = 该技能没有资源文件。
    package_dir: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class Tenant(Base):
    """组织（租户）。

    它本身就是隔离边界，因此**不**继承 TenantMixin——它没有上级租户。
    """

    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # active / disabled：停用后该租户的所有请求都会被拒
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class Membership(TenantScoped):
    """成员关系：把某个身份（OIDC subject）绑到租户内的角色。

    有了它，角色就不必完全信任 IdP 的 claim——平台可以按租户覆盖。
    API Key 本身带角色，不需要 membership。
    """

    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("tenant_id", "subject", name="uq_memberships_tenant_subject"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    # 与 Principal.key_id 对齐，例如 oidc:user-1
    subject: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="viewer")
    # 成员可读的数据级别上限（V0.5）。默认 L4（不限制）；
    # 下调到 L2 表示"这个人看不到 L3/L4 的数据"，即使他有所在资源的 ABAC 权限。
    max_sensitivity: Mapped[str] = mapped_column(String(2), nullable=False, default="L4", server_default="L4")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class User(TenantScoped):
    """用户（人）。

    偏好这类个人数据归属到**人**，而不是归属到凭据：API Key 模式下一个人
    通常不止一把密钥（工作机 + CI + 备份），如果偏好按密钥存，同一个人会
    看到多套偏好。因此这里给「人」建一份档案，多把密钥通过 `ApiKey.user_id`
    绑定到同一个人，共享同一套偏好。

    `subject` 是**租户内**唯一的外部标识：
    - OIDC → `oidc:<sub>`；
    - 密钥自动建档 → `api_key:<key_id>`；
    - 管理员手工建人 → `local:<任意>`。

    为什么继承 `TenantScoped`：仓库有条结构性不变量——除 `Tenant` 外所有表都要
    被 ORM 的租户过滤管到（`tests/identity/test_tenancy_orm.py`）。同一个人在两个租户里
    是两条独立记录（租户内唯一，不是全局唯一）。
    """

    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("tenant_id", "subject", name="uq_users_tenant_subject"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    # 外部标识；租户内唯一
    subject: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    # oidc / api_key / local
    auth_source: Mapped[str] = mapped_column(String(20), nullable=False, default="local")
    # 用户名密码登录用；为空表示该用户只能用 OIDC / API Key。
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # 平台超管标记：密码登录的引导管理员需要它才能进跨租户控制台。
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # 邮箱（可空）。目前只用于**邀请**：管理员邀请时填邮箱，
    # 被邀人接受邀请后按邮箱对上号。没有邮箱的用户不能被邀请流程匹配到。
    email: Mapped[str | None] = mapped_column(String(320), nullable=True, index=True)
    # 自定义头像（与 Agent 同一套存取方式）：文件进 StorageBackend，
    # 库里只存 key / content_type / sha256。没有头像时前端回退到按
    # display_name 生成的 DiceBear 图。
    avatar_key: Mapped[str | None] = mapped_column(String(300), nullable=True)
    avatar_content_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    avatar_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    avatar_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class PasswordSession(TenantScoped):
    """用户名密码登录签发的会话令牌。

    只存 token 的 SHA-256 摘要；明文只返回给浏览器一次。
    会话随 `expires_at` 过期，也可以在退出登录时立即删除。
    """

    __tablename__ = "password_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ApiKey(TenantScoped):
    """API 密钥。

    只保存 SHA-256 摘要，明文仅在创建/引导时返回或打印一次。
    key_prefix 用于在列表页里辨认是哪一把，不参与鉴权。

    `user_id` 指向这把密钥代表的人（`users.id`）：多把密钥可以绑定到同一个人，
    从而共享同一套偏好。**不建外键**：密钥行与用户行同属一个租户，引用关系
    由服务层保证，外键只会让「删用户」变成一个需要额外顺序的坑。
    """

    __tablename__ = "api_keys"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    # 密钥名保持全局唯一（人类标签，管理面小）；真正区分租户的是 tenant_id
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    key_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    # 哈希全局唯一：一把密钥只属于一个租户
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="viewer")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # 这把密钥代表的人。建密钥时自动建档（subject=`api_key:<key_id>`），
    # 也可以显式绑定到已存在的人；改绑走 API Key 管理端点。
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # 平台超管：可以跨租户读用量/成本。**不能通过 API 授予**，
    # 只能由引导流程或运维直接改库——授予它等于授予「看所有租户的账单」。
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Preference(TenantScoped):
    """某个人在某个租户里的个人偏好（语言、主题、界面密度……）。

    为什么是**租户作用域**：仓库有条结构性不变量——除 `Tenant` 外所有表都要
    继承 `TenantScoped`，否则 ORM 的租户过滤管不到它
    （`tests/identity/test_tenancy_orm.py` 会失败）。偏好在租户内也是个人数据：
    不同租户可以有各自的默认语言与主题。

    归属键是 `user_id`（`users.id`）而不是密钥 id：**同一个人用两把密钥登录
    应该看到同一套偏好**。按密钥存会把「一个人」切成「几把钥匙」。
    """

    __tablename__ = "preferences"

    # tenant_id 是主键的一部分：同一个人在不同租户里是两条独立记录。
    # 这里显式重写继承来的列，把 tenant_id 纳入 ORM 主键——
    # 否则 ORM 会把 (user_id, key) 当成唯一标识，跨租户写入就会撞主键。
    tenant_id: Mapped[str] = mapped_column(
        String(36), default=current_tenant, nullable=False, index=True, primary_key=True
    )
    # 归属到人（users.id），不是归属到某把密钥
    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    # 值的 JSON 文本。"null" 表示这个偏好被显式删除。
    value_json: Mapped[str] = mapped_column(Text, nullable=False, default="null")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class RunCost(TenantScoped):
    """一次运行的计费快照（V0.4）。

    为什么单独一张表、而不是在 `runs` 上加几列：

    - **价格会变**。运行时算出来的金额必须留下当时的单价与币种，
      否则调价之后回看历史报表，数字会跟着一起变——账就对不上了；
    - 一次运行在「等待审批 → 续跑」时会被结算多次，这里按 run_id 唯一，
      续跑时更新同一条记录，而不是插一条新的；
    - 价格表里没有这个模型时也要留痕（`priced = False`），
      否则「没算钱」和「没消耗」会被混为一谈。

    金额用整数微单位（1e-6 币种单位）表示，见 `services/usage_reporting/pricing.py`。
    """

    __tablename__ = "run_costs"
    __table_args__ = (UniqueConstraint("run_id", name="uq_run_costs_run_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    run_id: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    agent_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # 计费时的模型名与单价快照：即使之后改了 Agent 的模型，也能解释这笔钱
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    input_price_micros: Mapped[int] = mapped_column(Integer, default=0)
    output_price_micros: Mapped[int] = mapped_column(Integer, default=0)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    input_cost_micros: Mapped[int] = mapped_column(Integer, default=0)
    output_cost_micros: Mapped[int] = mapped_column(Integer, default=0)
    total_cost_micros: Mapped[int] = mapped_column(Integer, default=0, index=True)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="USD")
    # False 表示价格表里没有这个模型：金额算不出来，不是 0 元
    priced: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class ToolDefinition(TenantScoped):
    """工具注册表条目。

    模型只能「看到」注册在这里的工具；未注册的工具名一律不存在。
    """

    __tablename__ = "tool_definitions"
    # 名称在租户内唯一
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_tool_definitions_tenant_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    # 入参的 JSON Schema；调用前必须通过它的校验。
    input_schema: Mapped[dict] = mapped_column(JSON, default=dict)
    # 该工具声明的权限标记，供策略与审计使用（例如 "read:time"）。
    permissions: Mapped[list] = mapped_column(JSON, default=list)
    timeout_seconds: Mapped[float] = mapped_column(Float, default=10.0)
    # builtin：平台内建的确定性实现；mcp：转发给已配置的 MCP 服务器；
    # executor：（V0.3）交给隔离执行器，当前一律拒绝。
    execution_type: Mapped[str] = mapped_column(String(20), default="builtin")
    # execution_type=mcp 时形如 {"server": "echo", "tool": "echo"}。
    # 只允许引用 settings.mcp_servers 里声明过的服务器名，不允许携带命令行。
    config: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # 由人显式声明该工具没有副作用。ask / plan 模式下只有 read_only 工具可见
    # （内建只读工具另见 services/conversations/conversation_modes.py 的白名单）。
    read_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # 该工具每次执行前都需要人工审批（HITL）。运行会在调用前暂停并落检查点。
    requires_approval: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # 审批链：非空时即使 requires_approval=False 也要求审批（多级审批）。
    approval_flow_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class AgentToolConfig(TenantScoped):
    """某个 Agent 对某个插件工具的配置值。

    和 `agents.tool_names`（用不用这个工具）是**正交**的两件事：这里放的是
    「用的时候按什么参数用」。字段由插件清单的 ``config_fields`` 声明，
    值只在这个表里，模型既看不到也改不了——它不是工具调用参数。

    不给 ``tool_definitions`` 建外键：工具行可能被删掉再重注册（比如换版本），
    而配置值仍然属于这个 Agent。执行时按名字查，查不到就当成空配置。
    """

    __tablename__ = "agent_tool_configs"
    __table_args__ = (UniqueConstraint("tenant_id", "agent_id", "tool_name", name="uq_agent_tool_configs_scope"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), nullable=False, index=True)
    tool_name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class PluginHookBinding(TenantScoped):
    """一个租户对某个钩子插件的启用记录。

    钩子是**宿主级代码**（装插件是平台超管），但「让它在我的租户里干预工具调用」
    是租户自己的决定——所以启用状态按租户存，没有记录就是不启用。

    `events` 是这个租户订阅的事件子集（``before_tool`` / ``after_tool``），
    与插件清单的交集才生效：插件能做哪些事件由清单声明，租户只决定要不要。
    """

    __tablename__ = "plugin_hook_bindings"
    __table_args__ = (UniqueConstraint("tenant_id", "plugin_name", name="uq_plugin_hook_bindings_scope"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    plugin_name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    events: Mapped[list] = mapped_column(JSON, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class PolicyRule(TenantScoped):
    """服务端策略规则。

    agent_id 为空表示全局规则；priority 越大越优先；同优先级下 deny 胜过 allow。
    没有任何 allow 命中时默认拒绝（deny-by-default）。
    """

    __tablename__ = "policy_rules"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    agent_id: Mapped[str | None] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), nullable=True, index=True
    )
    # 具体工具名，或 "*" 表示任意工具。
    tool_name: Mapped[str] = mapped_column(String(120), nullable=False)
    effect: Mapped[str] = mapped_column(String(10), nullable=False)  # allow | deny
    priority: Mapped[int] = mapped_column(Integer, default=100)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # 覆盖工具上的审批链：命中这条规则时用它，而不是工具默认值。
    approval_flow_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class ToolInvocation(TenantScoped):
    """一次工具调用的持久记录（无论成功、被拒还是失败）。

    故意不建到 agents 的外键：审计记录不应随 Agent 删除而消失。
    """

    __tablename__ = "tool_invocations"

    file_checkpoint: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    run_id: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    agent_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    conversation_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    tool_name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    arguments: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # succeeded | denied | failed
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 该结果是否因过大而从模型上下文里旁路掉了（完整数据仍在 result 里）
    offloaded: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # 结果序列化后的字符数；旁路时用来告诉模型这份数据有多大
    result_chars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ToolArtifact(TenantScoped):
    """隔离执行器产生的文件产物。

    文件本身落在 `ARTIFACT_DIR/<tenant>/<invocation>/...`，这里只保存索引；
    删除记录不会自动删文件（与审计同一思路：记录先于清理）。
    """

    __tablename__ = "tool_artifacts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "invocation_id", "path", name="uq_tool_artifacts_invocation_path"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    invocation_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    run_id: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    tool_name: Mapped[str] = mapped_column(String(120), nullable=False)
    # 相对 output 目录的路径，统一用 / 分隔
    path: Mapped[str] = mapped_column(String(400), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    # 产物级别（V0.5）：取「输入挂载产物级别」与「工具声明的 max_sensitivity」的较严者。
    sensitivity: Mapped[str] = mapped_column(String(2), nullable=False, default="L1", server_default="L1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class AuditLog(TenantScoped):
    """审计事件。同样不挂外键，保证记录不可被级联删除。

    只追加：`seq` / `prev_hash` / `entry_hash` 构成按租户的哈希链，
    任何改写、删除或插入都会在 `verify_chain` 时暴露。
    """

    __tablename__ = "audit_logs"
    # 审计列表与留存清理都按「租户 + 时间窗」扫，created_at 单列索引在这里不够用。
    __table_args__ = (Index("ix_audit_logs_tenant_created", "tenant_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    # 租户内单调递增序号；历史行可能为 NULL（引入哈希链之前写入的）
    seq: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    prev_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    entry_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    run_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    request_id: Mapped[str | None] = mapped_column(String(60), nullable=True)
    actor: Mapped[str] = mapped_column(String(80), nullable=False)
    action: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    resource: Mapped[str] = mapped_column(String(200), nullable=False)
    decision: Mapped[str | None] = mapped_column(String(10), nullable=True)  # allow | deny | None
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)


# ----------------------------------------------------------------------
# AI 网关的硬配额（V1.0）
# ----------------------------------------------------------------------


class QuotaLimit(TenantScoped):
    """配额上限配置。

    **只有非敏感的东西才进库**：这里存的是「一把密钥每天最多 20 万 token」
    这种数字，不是凭据。上游连接信息仍然只在环境变量里。

    作用域回退顺序是 key → agent → tenant → global：
    越具体的越优先。没给 key 的内部调用（定时任务、记忆提炼）会落到
    agent / tenant / global 上，而不是「无配额放行」。
    """

    __tablename__ = "quota_limits"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "scope_type",
            "scope_id",
            "window_kind",
            name="uq_quota_limits_scope",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    # key | agent | tenant | global
    scope_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    # 具体作用域的对象 id；global 用空串
    scope_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    # hour | day | month
    window_kind: Mapped[str] = mapped_column(String(10), nullable=False)
    limit_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 运行次数上限；None = 不限
    limit_runs: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class QuotaLedger(TenantScoped):
    """某个窗口内的实时用量。

    `reserved_tokens` 是**已经预留但还没结算**的额度，
    `consumed_tokens` 是已结算的。两个数加起来才是当前占用的额度——
    只看已结算的话，并发请求会在结算前同时放行，超出上限。
    """

    __tablename__ = "quota_ledgers"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "scope_type",
            "scope_id",
            "window_kind",
            "window_start",
            name="uq_quota_ledgers_window",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    scope_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    scope_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    window_kind: Mapped[str] = mapped_column(String(10), nullable=False)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reserved_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    consumed_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reserved_runs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    consumed_runs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class QuotaReservation(TenantScoped):
    """一次模型请求的预留凭证。

    状态机：`held` → `settled`（按实际用量结算）/ `released`（首 token 前失败，
    全额释放）/ `expired`（进程崩了没结算，由回收循环释放）。
    """

    __tablename__ = "quota_reservations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    # 归属的运行 id。HITL 审批挂起后续跑同一个 run 时，**同一个 run 只计一次运行数**。
    run_id: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    ledger_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    reserved_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    settled_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # held | settled | released | expired
    state: Mapped[str] = mapped_column(String(20), nullable=False, default="held", index=True)
    # 这次预留是否已经给该 run 记过一次「运行数」
    run_counted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


# ----------------------------------------------------------------------
# 资源级授权（ABAC）
# ----------------------------------------------------------------------


class AbacRule(TenantScoped):
    """一条资源级授权规则。

    与 RBAC 的分工：RBAC 决定「这个角色能不能做这类操作」，ABAC 决定
    「这个角色能不能对**这一个**资源做这个操作」。只有为某个资源类型配置了
    规则，该类型才进入 ABAC 管辖；没有规则时完全沿用 RBAC（不做隐式收紧）。

    `match` 是资源属性等值匹配，键支持 `id` / `name` / `owner_id` /
    `labels.<key>`，值可以是字面量，也可以是 `$subject.user_id` /
    `$subject.key_id` / `$subject.role` 这样的主体属性引用。
    """

    __tablename__ = "abac_rules"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_abac_rules_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # allow | deny
    effect: Mapped[str] = mapped_column(String(10), nullable=False, default="allow")
    # agent | knowledge_base | *
    resource_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    # read | write | *
    action: Mapped[str] = mapped_column(String(20), nullable=False, default="*")
    # 空列表 = 不限制主体
    subject_roles: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default=text("('[]')"))
    subject_user_ids: Mapped[list] = mapped_column(
        JSON, nullable=False, default=list, server_default=text("('[]')")
    )
    # 资源属性等值匹配；空对象 = 匹配该类型/动作下的全部资源
    match: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default=text("('{}')"))
    # 数字小的先评估；deny 最终优先于 allow（见 services/governance/abac.py）
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


# ----------------------------------------------------------------------
# 按工具调用次数配额
# ----------------------------------------------------------------------


class ToolQuotaLimit(TenantScoped):
    """工具调用次数上限。

    与 token 配额是两条独立的账：token 配额管「模型花了多少」，
    这里管「工具被调了多少次」。两者都按 key → agent → tenant → global 回退，
    但工具配额多一个 `tool_name` 维度，`*` 表示该作用域下所有工具。
    """

    __tablename__ = "tool_quota_limits"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "scope_type",
            "scope_id",
            "tool_name",
            "window_kind",
            name="uq_tool_quota_limits_scope",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    scope_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    scope_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    # 具体工具名，或 "*" 表示该作用域下所有工具
    tool_name: Mapped[str] = mapped_column(String(120), nullable=False, default="*", index=True)
    window_kind: Mapped[str] = mapped_column(String(10), nullable=False)
    limit_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class ToolQuotaUsage(TenantScoped):
    """某个窗口内已经发生的工具调用次数。"""

    __tablename__ = "tool_quota_usages"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "scope_type",
            "scope_id",
            "tool_name",
            "window_kind",
            "window_start",
            name="uq_tool_quota_usages_window",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    scope_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    scope_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    tool_name: Mapped[str] = mapped_column(String(120), nullable=False, default="*")
    window_kind: Mapped[str] = mapped_column(String(10), nullable=False)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class ToolQuotaCharge(TenantScoped):
    """一次工具调用的扣费凭证。

    `(invocation_id, usage_id)` 唯一：HITL 审批通过后的重放会复用同一个 invocation，
    靠这条唯一约束保证同一次逻辑调用只扣一次；一个调用可能同时占用多个窗口
    （小时 + 天），所以每个窗口一条凭证。工具调用本身会失败/重试，
    但「调用发生了」是事实，扣了就扣了。
    """

    __tablename__ = "tool_quota_charges"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "invocation_id",
            "usage_id",
            name="uq_tool_quota_charges_invocation_usage",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    invocation_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    usage_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


# ----------------------------------------------------------------------
# 审计哈希链的外部锚定
# ----------------------------------------------------------------------


class AuditAnchor(TenantScoped):
    """一次链头锚定。

    哈希链只能证明「局部篡改会被发现」，删掉尾部记录时剩余链仍然自洽。
    锚定把「某个时刻的链头」记到本表**以及**外部介质（文件 / HTTP 端点），
    于是「删掉锚点之后的记录」会表现为 `head_seq < anchor.seq`，可以被检出。

    本表自身也是哈希链（`prev_anchor_hash` → `anchor_hash`），
    防止有人只改锚点表来掩盖。
    """

    __tablename__ = "audit_anchors"
    __table_args__ = (UniqueConstraint("tenant_id", "seq", "entry_hash", name="uq_audit_anchors_head"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    # 被锚定的审计记录：链上第 seq 条，其 entry_hash 就是当时的链头
    seq: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    entry_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    prev_anchor_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    anchor_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # db | file | http
    backend: Mapped[str] = mapped_column(String(20), nullable=False, default="db")
    # 外部介质里的位置/地址；db 后端为空串
    external_ref: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    # pending | published | failed
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", index=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor: Mapped[str] = mapped_column(String(80), nullable=False, default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ----------------------------------------------------------------------
# 语义缓存（V1.2）
# ----------------------------------------------------------------------


class SemanticCacheEntry(TenantScoped):
    """一次可复用的最终回答。

    只存**归一化 prompt 的哈希 + 向量**，不存原始问题；回答本身是模型输出，
    按租户隔离后保留到 TTL。`config_hash` 把模型、系统提示词、技能、模式
    绑在一起——配置一变，旧缓存自然不命中，不需要额外失效任务。
    """

    __tablename__ = "semantic_cache_entries"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "agent_id",
            "config_hash",
            "prompt_hash",
            name="uq_semantic_cache_prompt",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    agent_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    model: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    # 归一化 prompt 的 sha256；同一条问题精确命中时不必算余弦。
    prompt_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # 模型 + system 提示词 + 技能 + 模式 的指纹，配置变更即失效。
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    embedding: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    response: Mapped[str] = mapped_column(Text, nullable=False)
    hit_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_hit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


# ----------------------------------------------------------------------
# Prompt 防火墙 / 内容审核（V1.2）
# ----------------------------------------------------------------------


class GuardrailPolicy(TenantScoped):
    """一组 input / output 规则。

    `rules` 是 `[{"name": ..., "pattern": ...}]`；`action` 决定命中后怎么处理。
    `direction` 只有 input / output 两值：输入在调用模型前检查，输出在回复落库前检查。
    """

    __tablename__ = "guardrail_policies"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_guardrail_policy_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    direction: Mapped[str] = mapped_column(String(10), nullable=False, default="input")
    action: Mapped[str] = mapped_column(String(10), nullable=False, default="block")
    rules: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default=text("('[]')"))
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class GuardrailEvent(TenantScoped):
    """一次命中。

    只记规则名、方向、动作、内容哈希与长度，**不记原文**：
    审计能回答「谁在什么时候被哪条规则拦了」，但不能变成第二份内容库。
    """

    __tablename__ = "guardrail_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    policy_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    direction: Mapped[str] = mapped_column(String(10), nullable=False, default="input")
    action: Mapped[str] = mapped_column(String(10), nullable=False)
    rule: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    content_chars: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    run_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)


# ---------------------------------------------------------------------------
# 以下是「半成品缺口补齐」批次新增的表（见 docs/features/planning/gap-closing-plan.md §7.1）。
# 集中放在这里、并且**只由一处落迁移**：迁移链是线性单链，
# 多个分支各写一个迁移必然分叉（见 gap-closing-plan.md §0 的「关键前置」）。
# ---------------------------------------------------------------------------


class ConversationVersion(TenantScoped):
    """会话在某一时刻的完整消息快照。

    消息表本身没有版本维度，所以「回到第 N 轮时的会话长什么样」无处可查。
    这里存全量快照（`snapshot` 是 JSON 数组），配合 `version` 单调递增，
    就能回答「这个会话在某刻有哪些消息」。

    **恢复不覆写原消息表**——覆写会破坏「历史即真相」与审计哈希链；
    恢复的实现是拿快照复制出一个**新会话**（复用 conversation_fork 的复制路径）。

    `summary` / `summary_message_count` 一起存：会话的摘要状态与消息列表
    必须一致，否则会出现「分支凭空多出它没有的对话」。
    """

    __tablename__ = "conversation_versions"
    __table_args__ = (
        UniqueConstraint("conversation_id", "version", name="uq_conversation_versions_conversation_version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    # 快照：[{"role": str, "content": str, "created_at": str}]，按 (created_at, id) 排序。
    snapshot: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default=text("('[]')"))
    message_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # 摘要状态：与消息列表同版本，不一致会导致恢复出来的会话「多出对话」。
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_message_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # auto（每轮响应后自动）/ manual（用户手动存档）/ fork（分叉时留的）
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="auto", server_default="auto")
    label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    created_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)


class MembershipInvitation(TenantScoped):
    """加入租户的邀请。

    现状 `POST /memberships` 要求管理员**事先知道对方的 IdP subject**
    （如 `oidc:github|12345`）——但对方还没登录过，管理员根本不知道那个 sub。
    邀请把这一步变成「先发一次性令牌，接受时再绑定身份」。

    `token_hash` 只存 SHA-256（与 `ApiKey.key_hash`、`PasswordSession.token_hash` 一致），
    明文**只在创建时返回一次**。
    """

    __tablename__ = "membership_invitations"
    __table_args__ = (UniqueConstraint("tenant_id", "token_hash", name="uq_membership_invitations_tenant_token"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # 被邀人标识。**不存 subject**——对方还没登录，sub 未知。
    email: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    # oidc / local / ldap：接受时用哪条路径拿身份
    provider: Mapped[str] = mapped_column(String(20), nullable=False, default="oidc", server_default="oidc")
    # 接受后授予的租户内角色
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="viewer", server_default="viewer")
    invited_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class UserIdentity(TenantScoped):
    """外部身份绑定。

    `User.subject` 是**单值**（租户内唯一），一个人只能有一个身份字符串。
    一个人同时有 OIDC 与 LDAP 账号（或两个 IdP 的账号）时，
    需要一张映射表把「(provider, external_id)」指到同一个 `User`。
    """

    __tablename__ = "user_identities"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "provider", "external_id", name="uq_user_identities_tenant_provider_subject"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # oidc / ldap
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    # IdP 侧的用户标识（OIDC 的 sub / LDAP 的 DN）
    external_id: Mapped[str] = mapped_column(String(300), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OidcProvider(TenantScoped):
    """一个可登录的 OIDC 身份源。

    `core/config.py` 的 `oidc_issuer` 只能配**一个** issuer，
    与「一个 issuer 一套 client」的授权码模式冲突，所以落表。
    `client_secret` 用 AES-256-GCM 加密（复用 `services/governance/secrets.py` 的基建），
    **列表接口不返回明文**。
    """

    __tablename__ = "oidc_providers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    issuer: Mapped[str] = mapped_column(String(300), nullable=False)
    client_id: Mapped[str] = mapped_column(String(200), nullable=False)
    # 加密后的 client_secret（AES-256-GCM，密文含 nonce）
    client_secret: Mapped[str] = mapped_column(Text, nullable=False, default="")
    redirect_uri: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class ModelDownloadJob(TenantScoped):
    """本地模型下载任务（Ollama / ONNX 通用）。

    照 `IndexJob` 的形状：**任务持久化在库里**，进程重启后没做完的还在，
    下一次轮询接着做。Octop 的同类实现是内存态（进程重启任务全丢），
    那是这里刻意不照抄的地方。

    `kind` 区分 ollama / onnx —— 两种下载的协议不同，但任务状态机一样。
    """

    __tablename__ = "model_download_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="ollama", server_default="ollama")
    model_name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    # pending / running / succeeded / failed
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending", server_default="pending", index=True
    )
    error: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default=text("('')"))
    # 0..100；拉取进度回写要节流（SQLite 写锁竞争）
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RuntimeSetting(TenantScoped):
    """租户级运行时配置（界面可改，不必重启即生效）。

    与 `core/config.py` 的 `Settings` 分层：
    `Settings`（环境变量，运维的底线）→ 这里的租户级覆盖 → 读取优先级
    **租户级 > 环境变量 > 默认值**，即环境变量永远能覆盖界面值。

    `value` 是**加密**的（复用 `services/governance/secrets.py` 的 AES-256-GCM）——
    运行时配置里会有 API Key 这类凭据。列表接口只返回 `has_value` 布尔。
    """

    __tablename__ = "runtime_settings"
    __table_args__ = (UniqueConstraint("tenant_id", "key", name="uq_runtime_settings_tenant_key"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    key: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    # 加密后的值（AES-256-GCM，密文含 nonce）
    value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # str / int / float / bool —— 决定解密后怎么转型
    value_type: Mapped[str] = mapped_column(String(16), nullable=False, default="str", server_default="str")
    updated_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class ToolCatalog(TenantScoped):
    """工具目录：按场景把工具名打包。

    目录只是**工具名的有序集合 + 一句描述**，不引入执行语义、不改治理链——
    执行时仍然是「Agent 绑了哪些工具 → 工具网关校验 → 审计 → 执行」这条路。
    """

    __tablename__ = "tool_catalogs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default=text("('')"))
    # 内置出厂目录随代码发布（agent_templates 的做法）；自定义目录由租户建。
    is_builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class ToolCatalogItem(TenantScoped):
    """目录里的一项：一个工具名 + 顺序。"""

    __tablename__ = "tool_catalog_items"
    __table_args__ = (UniqueConstraint("catalog_id", "tool_name", name="uq_tool_catalog_items_catalog_tool"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    catalog_id: Mapped[str] = mapped_column(ForeignKey("tool_catalogs.id", ondelete="CASCADE"), index=True)
    tool_name: Mapped[str] = mapped_column(String(120), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")


class BackupRun(TenantScoped):
    """一次备份的执行记录。

    备份失败要**可见**：不能只写一行日志。状态机照 `IndexJob` 的形状，
    失败时 `error` 里放原因，审计里也有一次 `backup.failed`。
    """

    __tablename__ = "backup_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    # manual（界面手动导出）/ scheduled（自动调度）
    trigger: Mapped[str] = mapped_column(String(16), nullable=False, default="manual", server_default="manual")
    # pending / running / succeeded / failed
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending", server_default="pending", index=True
    )
    # 落到 StorageBackend 的对象 key（成功后可据此取回）
    storage_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    error: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default=text("('')"))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ImpersonationGrant(TenantScoped):
    """平台超管的代操作授权。

    **租户 = 被代操作的租户**（`tenant_id` 由创建时切换的目标租户决定）。
    授权不是「静默切换」：必须填原因、有明确有效期、可撤销，且每一次写操作
    都会留下 `impersonation.write` 审计。
    """

    __tablename__ = "impersonation_grants"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    # 发起人（审计主体，如 key:<id>）
    grantor: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    # 目标用户（可选）：为空表示「以该租户管理员身份」排查问题
    target_user: Mapped[str | None] = mapped_column(String(200), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    # read_only / read_write
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default="read_only", server_default="read_only")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class ImpersonationSession(TenantScoped):
    """一次代操作会话：`imp_` 令牌只存 SHA-256，明文只在创建响应出现一次。"""

    __tablename__ = "impersonation_sessions"
    __table_args__ = (UniqueConstraint("tenant_id", "token_hash", name="uq_impersonation_sessions_tenant_token"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    grant_id: Mapped[str] = mapped_column(ForeignKey("impersonation_grants.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class ExpertPackage(TenantScoped):
    """专家包（逻辑包）：一组 Agent + Skill 的可发布单元。

    包内**不含可执行代码**：只有提示词、技能文本与元数据。要执行代码走插件/执行器。
    """

    __tablename__ = "expert_packages"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_expert_packages_tenant_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default=text("('')"))
    author: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class ExpertPackageVersion(TenantScoped):
    """包的一个版本：manifest 原文 + 内容摘要 + 存储位置。"""

    __tablename__ = "expert_package_versions"
    __table_args__ = (UniqueConstraint("package_id", "version", name="uq_expert_package_versions_pkg_version"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    package_id: Mapped[str] = mapped_column(ForeignKey("expert_packages.id", ondelete="CASCADE"), index=True)
    version: Mapped[str] = mapped_column(String(40), nullable=False)
    manifest: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    storage_key: Mapped[str] = mapped_column(String(300), nullable=False)
    # 可选签名（HMAC-SHA256，十六进制）。为空表示未签名。
    signature: Mapped[str | None] = mapped_column(String(128), nullable=True)
    signed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class ExpertInstallation(TenantScoped):
    """某个租户装了哪个版本，以及它创建了哪些资源（卸载时只删没改过的）。"""

    __tablename__ = "expert_installations"
    __table_args__ = (UniqueConstraint("tenant_id", "package_id", name="uq_expert_installations_tenant_package"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    package_id: Mapped[str] = mapped_column(ForeignKey("expert_packages.id", ondelete="CASCADE"), index=True)
    version_id: Mapped[str] = mapped_column(String(36), nullable=False)
    version: Mapped[str] = mapped_column(String(40), nullable=False)
    # {"agents":[{"id","name","system_prompt"}], "skills":[{"id","name","instructions"}]}
    resources: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    installed_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class BridgeConnection(TenantScoped):
    """一条与对端实例的互联连接（见 docs/features/integrations/instance-bridge.md）。

    **双方各存一行，`connection_id` 必须相同**：发起方建连时生成它，握手
    `hello_ack` 里对端回同一个值；对端（inbound）也用它做身份命名
    （`bridge:<connection_id>`）。用同一个字符串而不是两套 id，是为了让
    审计里「谁在什么时候用了哪个连接」在两侧对得上。

    `secret_ct` 只存在于 **outbound** 行：它是配对时对端签发的 API Key 密文，
    AAD 绑 `bridge:<tenant_id>:<connection_id>`。inbound 行不保存任何凭据——
    它每次握手时现建一把 `bridge:<connection_id>` 的密钥放在进程内存里，
    断开即停用（明文永不落库，也不进审计）。
    """

    __tablename__ = "bridge_connections"
    __table_args__ = (UniqueConstraint("connection_id", name="uq_bridge_connections_connection"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    # 双方一致的连接标识（32 位 uuid hex）。它出现在对端用户名、审计 actor 里。
    connection_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    owner_user_id: Mapped[str] = mapped_column(String(36), nullable=False, default="")
    # 对端地址：outbound 是 `https://peer` / `http://peer:8000`；inbound 记握手时
    # 对端自报的地址，只用于展示，不参与任何请求。
    peer_base_url: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    peer_instance_id: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    peer_user_id: Mapped[str] = mapped_column(String(36), nullable=False, default="")
    # outbound / inbound
    direction: Mapped[str] = mapped_column(String(16), nullable=False, default="outbound")
    # connecting / connected / disconnected / error
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="disconnected")
    last_error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # 仅 outbound：对端签发的 API Key 密文（AES-256-GCM）。
    secret_ct: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 对端 hello 里报的能力清单；只用来看「这条连接能做什么」，不参与授权判定。
    capabilities: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RetentionPolicy(TenantScoped):
    """按数据类别的留存策略（V0.5 P1）。

    一条策略就是「某类数据保留多少天」。`days <= 0` 或 `enabled = False` 表示
    不清理——默认全关，开通留存必须是一次显式动作。

    **审计不在这张表的管辖范围内**：审计是证据，它的保留期由审计归档策略
    单独决定，不能被「数据留存」顺手删掉（否则第一个动作就是删掉自己的罪证）。
    """

    __tablename__ = "retention_policies"
    __table_args__ = (UniqueConstraint("tenant_id", "data_class", name="uq_retention_policies_scope"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    # conversation / memory / artifact / document
    data_class: Mapped[str] = mapped_column(String(20), nullable=False)
    # 保留天数；<= 0 表示不清理（即使 enabled=True）。
    days: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class UserGroup(TenantScoped):
    """用户组：把「一批人」当成一个授权主体（V1.2，见 docs/features/governance/user-groups.md）。

    为什么需要组：现有的 ABAC 规则只能按 `owner_id` 做等值匹配，能表达
    「只有我」，表达不了「我和我的组」。若按人逐条授权，资源数 × 人数
    会让授权表膨胀，而且「把人移出」要逐条回收——组把「授权」和
    「成员变化」解耦：授权只引用组，成员进出由组自己维护。

    组本身**不携带权限**：`viewer` 组员不会因为入组而多出任何 RBAC 权限点，
    组只影响资源级共享（`ResourceGrant`）。
    """

    __tablename__ = "user_groups"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_user_groups_tenant_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class UserGroupMember(TenantScoped):
    """组成员：`user_id` 指向 `users.id`（人），不是 API Key。

    与偏好、ABAC 的主体口径一致：同一个人用两把密钥登录，仍然是同一个组员。
    不做级联删除的外键：删人要显式清理组关系，否则「删人」会变成一次
    看不见的批量授权变更。
    """

    __tablename__ = "user_group_members"
    __table_args__ = (UniqueConstraint("group_id", "user_id", name="uq_user_group_members"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    group_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class ResourceGrant(TenantScoped):
    """把资源按组共享出去：`read` 可看，`use` 可开新会话/发消息但**不可改配置**。

    授权是**加法**：它只会让原本被资源规则拒绝的人也能访问，不会扩大
    被拒绝的范围；敏感级别上限仍然先于它生效（L2 成员拿到 L3 资源
    的共享也一样被挡）。

    为什么按 `resource_type` 而不是只做 `agent`：知识库、产物将来要用同一套
    「共享给某个组」的语义，换一张表会让回收逻辑分叉。
    """

    __tablename__ = "resource_grants"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "resource_type",
            "resource_id",
            "group_id",
            name="uq_resource_grants_target",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    group_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    # read / use：`use` 蕴含 `read`（能开工单的人当然能看配置）。
    permission: Mapped[str] = mapped_column(String(16), nullable=False, default="read", server_default="read")
    created_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class CrawlJob(TenantScoped):
    """网页抓取任务：后台跑 ``scripts/crawl_site.py``，产物落在租户数据目录。

    任务本身只保存参数与状态；进度、文件清单从 ``manifest.jsonl`` 实时读取，
    不在数据库里复制一份页面记录。这样脚本仍是唯一抓取实现，页面只是壳。
    """

    __tablename__ = "crawl_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="queued", server_default="queued", index=True
    )
    seed_urls: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default=text("('[]')"))
    max_depth: Mapped[int] = mapped_column(Integer, nullable=False, default=2, server_default="2")
    max_pages: Mapped[int] = mapped_column(Integer, nullable=False, default=50, server_default="50")
    delay_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=1.0, server_default="1.0")
    same_origin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    respect_robots: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    # 相对 CRAWLER_DATA_DIR 的租户/任务路径；只由服务端生成，不接受用户输入。
    output_dir: Mapped[str] = mapped_column(String(1024), nullable=False, default="", server_default="")
    saved_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    returncode: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    error: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default=text("('')"))
    created_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
