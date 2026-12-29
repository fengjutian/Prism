from datetime import datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.prompt_defaults import DEFAULT_SYSTEM_PROMPT
from app.models.base import TenantScoped, now_utc

if TYPE_CHECKING:
    from app.models.entities import Conversation


class Agent(TenantScoped):
    __tablename__ = "agents"
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="standard", server_default="standard")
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
    # 无附件、无图片」的确定性问答读写缓存；见 services/agents/models/semantic_cache.py。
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
    _scope: Mapped[str | None] = mapped_column("tool_scope", String(16), nullable=True)
    template_state: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    @property
    def tool_scope(self) -> str:
        return self._scope or ("allowlist" if self.tool_names else "all_allowed")

    @tool_scope.setter
    def tool_scope(self, value: str) -> None:
        self._scope = value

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
