from datetime import datetime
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
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import TenantScoped, now_utc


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
    # 库级切块/检索配置（为空/0 表示沿用全局 settings 的旧行为）。
    chunk_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chunk_overlap: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 库级原件保留：None=沿用全局 KNOWLEDGE_KEEP_ORIGINALS，True/False=本库覆盖。
    keep_originals: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # 会话绑定该库时是否自动检索（False 时仍可由模型调用 knowledge_search 按需检索）。
    auto_retrieve: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    # 短文档全文注入上限（0=不启用）。库内文档总字数不超过该值时直接把全文放进上下文。
    full_text_max_chars: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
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
    tags: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default=text("('[]')"))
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
    input_source: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class KnowledgeChunk(TenantScoped):
    """检索单元。embedding 以 JSON 数组存，维度由建库时的实现决定。"""

    __tablename__ = "knowledge_chunks"
    __table_args__ = (Index("ix_knowledge_chunks_parent", "document_id", "parent_seq"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    knowledge_base_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[str] = mapped_column(ForeignKey("knowledge_documents.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list] = mapped_column(JSON, default=list)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 章节/标题位置：解析时若识别到标题，记录该片段所属的标题路径（如 "第 2 章 > 预算"）。
    section: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    # 所属父段（KnowledgeChunkGroup.seq）。空 = 旧索引未分组，按单块返回。
    parent_seq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 本块开头有多少字符是上一块的重叠。重建父段全文时据此去重。
    overlap_chars: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class KnowledgeChunkGroup(TenantScoped):
    """父段：标题条目、同级列表项与操作步骤各自保留边界的聚合单元。"""

    __tablename__ = "knowledge_chunk_groups"
    __table_args__ = (
        UniqueConstraint("tenant_id", "document_id", "seq", name="uq_knowledge_chunk_groups_doc_seq"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    knowledge_base_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[str] = mapped_column(ForeignKey("knowledge_documents.id", ondelete="CASCADE"), index=True)
    # 文档内父段序号（0 起）；子块的 parent_seq 指向它。
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    section: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    # 分组依据：document / section / item / limit。
    reason: Mapped[str] = mapped_column(String(20), nullable=False, default="document", server_default="document")
    text: Mapped[str] = mapped_column(Text, nullable=False)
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


class KnowledgeGraphDocument(TenantScoped):
    """一篇文档在知识图谱里的构建状态。"""

    __tablename__ = "knowledge_graph_documents"
    __table_args__ = (
        UniqueConstraint("tenant_id", "knowledge_base_id", "document_id", name="uq_knowledge_graph_documents_doc"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    knowledge_base_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[str] = mapped_column(ForeignKey("knowledge_documents.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", server_default="pending")
    error: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default=text("('')"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class KnowledgeGraphEntity(TenantScoped):
    """实体按片段落行；读取时按规范化名字合并，删除文档时随片段级联删除。"""

    __tablename__ = "knowledge_graph_entities"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "knowledge_base_id",
            "document_id",
            "chunk_id",
            "name_key",
            name="uq_knowledge_graph_entities_mention",
        ),
        Index("ix_knowledge_graph_entities_lookup", "tenant_id", "knowledge_base_id", "name_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    knowledge_base_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[str] = mapped_column(ForeignKey("knowledge_documents.id", ondelete="CASCADE"), index=True)
    chunk_id: Mapped[str] = mapped_column(ForeignKey("knowledge_chunks.id", ondelete="CASCADE"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    name_key: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    type: Mapped[str] = mapped_column(String(30), nullable=False, default="other", server_default="other")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default=text("('')"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class KnowledgeGraphRelation(TenantScoped):
    """实体关系按片段落行；权重是同一对实体在同一片段里的显式程度。"""

    __tablename__ = "knowledge_graph_relations"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "knowledge_base_id",
            "chunk_id",
            "source_key",
            "target_key",
            "label",
            name="uq_knowledge_graph_relations_mention",
        ),
        Index("ix_knowledge_graph_relations_source", "tenant_id", "knowledge_base_id", "source_key"),
        Index("ix_knowledge_graph_relations_target", "tenant_id", "knowledge_base_id", "target_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    knowledge_base_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[str] = mapped_column(ForeignKey("knowledge_documents.id", ondelete="CASCADE"), index=True)
    chunk_id: Mapped[str] = mapped_column(ForeignKey("knowledge_chunks.id", ondelete="CASCADE"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    source_key: Mapped[str] = mapped_column(String(255), nullable=False)
    target_key: Mapped[str] = mapped_column(String(255), nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default=text("('')"))
    strength: Mapped[float] = mapped_column(Float, nullable=False, default=5.0, server_default="5")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class KnowledgeGraphJob(TenantScoped):
    """一次图谱构建任务；进度按文档和片段双口径记录。"""

    __tablename__ = "knowledge_graph_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    knowledge_base_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    # graph：按文档抽取实体/关系；communities：生成社区摘要与全局归纳。
    kind: Mapped[str] = mapped_column(
        String(20), nullable=False, default="graph", server_default="graph", index=True
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending", server_default="pending", index=True
    )
    total_documents: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    processed_documents: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    total_chunks: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    processed_chunks: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    entity_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    relation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    error: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default=text("('')"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class KnowledgeGraphChunk(TenantScoped):
    """片段抽取缓存：同一片段文本在同一模型下不重复调用模型。"""

    __tablename__ = "knowledge_graph_chunks"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "knowledge_base_id",
            "model",
            "digest",
            name="uq_knowledge_graph_chunks_digest",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    knowledge_base_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class KnowledgeGraphAlias(TenantScoped):
    """实体别名规则：把别名归并到规范实体。"""

    __tablename__ = "knowledge_graph_aliases"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "knowledge_base_id",
            "alias_key",
            name="uq_knowledge_graph_aliases_key",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    knowledge_base_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    alias_key: Mapped[str] = mapped_column(String(255), nullable=False)
    alias_name: Mapped[str] = mapped_column(String(255), nullable=False)
    canonical_key: Mapped[str] = mapped_column(String(255), nullable=False)
    canonical_name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class KnowledgeGraphCommunity(TenantScoped):
    """图表里的社区摘要；kind=global 的汇总行覆盖整库。"""

    __tablename__ = "knowledge_graph_communities"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "knowledge_base_id",
            "kind",
            "community_key",
            name="uq_knowledge_graph_communities_key",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    knowledge_base_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="community")
    community_key: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    entity_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    relation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # 摘要来自哪些文档，级别取这些文档的最严者；列表/检索再按主体上限过滤。
    sensitivity: Mapped[str] = mapped_column(String(2), nullable=False, default="L1", server_default="L1")
    # 0=全局归纳（根），1=社区摘要（global 的子节点）。
    level: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    parent_key: Mapped[str] = mapped_column(String(64), nullable=False, default="global", server_default="global")
    # 社区内的实体/文档/证据片段；用于检索命中、引用回链和前端着色。
    entity_keys: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default=text("('[]')"))
    document_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default=text("('[]')"))
    chunk_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default=text("('[]')"))
    # 输入摘要；相同则复用摘要，避免每次全量重建都调用模型。
    input_digest: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)
