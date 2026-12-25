from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.schemas.common import SensitivityLevel, UtcDatetime

KnowledgeTag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]


class KnowledgeDocumentMetadata(BaseModel):
    category: str = Field(default="", max_length=120)
    source: str = Field(default="", max_length=500)
    tags: list[KnowledgeTag] = Field(default_factory=list, max_length=20)

    @field_validator("tags")
    @classmethod
    def _dedupe_tags(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))


class KnowledgeSearchFilters(KnowledgeDocumentMetadata):
    """检索时的文档元数据筛选：在 category/source 之外支持标题包含与标签（全部命中）。"""

    name_contains: str = Field(default="", max_length=200)


class KnowledgeDocumentMetadataUpdate(BaseModel):
    """文档元数据更新（PATCH 语义）：只改传了的字段。

    单独一个类型而不是复用 `KnowledgeDocumentMetadata`：后者同时被会话的
    知识库筛选条件使用，往里加 `sensitivity` 会让筛选参数莫名多出一个字段。
    """

    category: str | None = Field(default=None, max_length=120)
    source: str | None = Field(default=None, max_length=500)
    tags: list[KnowledgeTag] | None = Field(default=None, max_length=20)
    # 文档级数据级别（V0.5）；下调会写 `sensitivity.downgrade` 审计。
    sensitivity: SensitivityLevel | None = None

    @field_validator("tags")
    @classmethod
    def _dedupe_tags(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else list(dict.fromkeys(value))


class KnowledgeBaseCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    # 读取门：为空表示所有 Agent 可读；非空则只有这些 Agent 能通过工具检索
    allowed_agent_ids: list[str] = Field(default_factory=list, max_length=50)
    # 资源级授权属性（owner_id 由服务端写入）
    labels: dict[str, Any] = Field(default_factory=dict)
    # 库级数据级别（V0.5）：其下未显式打标的文档继承它。
    sensitivity: SensitivityLevel = "L1"
    # 库级切块配置：不传则沿用全局 settings（旧行为）。
    chunk_size: int | None = Field(default=None, ge=100, le=4000)
    chunk_overlap: int | None = Field(default=None, ge=0, le=1000)
    # 库级原件保留：不传=沿用全局 KNOWLEDGE_KEEP_ORIGINALS。
    keep_originals: bool | None = None
    auto_retrieve: bool = True
    full_text_max_chars: int = Field(default=0, ge=0, le=200_000)


class KnowledgeBaseUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    allowed_agent_ids: list[str] | None = Field(default=None, max_length=50)
    labels: dict[str, Any] | None = None
    sensitivity: SensitivityLevel | None = None
    chunk_size: int | None = Field(default=None, ge=100, le=4000)
    chunk_overlap: int | None = Field(default=None, ge=0, le=1000)
    keep_originals: bool | None = None
    auto_retrieve: bool | None = None
    full_text_max_chars: int | None = Field(default=None, ge=0, le=200_000)


class KnowledgeDocumentCounts(BaseModel):
    total: int = 0
    ready: int = 0
    pending: int = 0
    failed: int = 0
    updating: int = 0
    update_failed: int = 0


class KnowledgeBaseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    description: str
    embedding_model: str
    chunk_count: int
    document_counts: KnowledgeDocumentCounts = Field(default_factory=KnowledgeDocumentCounts)
    allowed_agent_ids: list[str] = Field(default_factory=list)
    owner_id: str | None = None
    labels: dict[str, Any] = Field(default_factory=dict)
    sensitivity: SensitivityLevel = "L1"
    chunk_size: int | None = None
    chunk_overlap: int | None = None
    keep_originals: bool | None = None
    auto_retrieve: bool = True
    full_text_max_chars: int = 0
    created_at: UtcDatetime


class KnowledgeDocumentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    folder_path: str = Field(default="", max_length=1024)
    # 先只支持纯文本导入；文件解析（PDF/OCR）是后续的事
    content: str = Field(min_length=1, max_length=500_000)
    # 不传则继承知识库级别（V0.5）。
    sensitivity: SensitivityLevel | None = None


class KnowledgeDocumentRead(KnowledgeDocumentMetadata):
    model_config = ConfigDict(from_attributes=True)
    id: str
    knowledge_base_id: str
    name: str
    folder_path: str = ""
    editable_text: bool = False
    chunk_count: int
    # 索引状态：pending（排队中）/ ready（可检索）/ failed（失败）。
    # 「已入库」不等于「可检索」——文件上传走后台队列，解析完才能搜。
    index_status: str = "ready"
    index_error: str = ""
    update_status: str = ""
    update_error: str = ""
    sensitivity: SensitivityLevel = "L1"
    sensitivity_source: str = "inherited"
    # 原件保留（KNOWLEDGE_KEEP_ORIGINALS）：`has_original` 为真才谈得上下载/重解析。
    has_original: bool = False
    original_name: str = ""
    original_size: int = 0
    created_at: UtcDatetime


class KnowledgeDocumentRename(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class KnowledgeChunkPreviewRequest(BaseModel):
    content: str = Field(min_length=1, max_length=500_000)


class ExternalDocumentUpsert(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=500_000)
    external_source: str = Field(default="default", min_length=1, max_length=120)
    folder_path: str = Field(default="", max_length=1024)
    category: str = Field(default="", max_length=120)
    source: str = Field(default="", max_length=500)
    tags: list[KnowledgeTag] = Field(default_factory=list, max_length=20)
    sensitivity: SensitivityLevel | None = None

    @field_validator("tags")
    @classmethod
    def _dedupe_tags(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))


class ExternalDocumentSyncResult(BaseModel):
    document_id: str
    status: Literal["created", "updated", "unchanged"]


class KnowledgeDocumentTextRead(BaseModel):
    content: str
    revision: str
    draft_content: str | None = None


class KnowledgeDocumentTextUpdate(BaseModel):
    content: str = Field(min_length=1, max_length=500_000)
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class KnowledgeFolderRead(BaseModel):
    name: str
    path: str


class KnowledgeFolderPath(BaseModel):
    folder_path: str = Field(max_length=1024)


class KnowledgeDocumentMove(BaseModel):
    """把一篇文档移动到目标知识库的指定目录（同一知识库也可用于改目录）。"""

    target_base_id: str = Field(min_length=1, max_length=36)
    folder_path: str = Field(default="", max_length=1024)


class KnowledgeFolderMove(BaseModel):
    """把源库的一个文件夹（含子目录）移动到目标库的指定父目录下。"""

    path: str = Field(min_length=1, max_length=1024)
    target_base_id: str = Field(min_length=1, max_length=36)
    target_folder_path: str = Field(default="", max_length=1024)


class KnowledgeFolderMoveResult(BaseModel):
    source_base_id: str
    target_base_id: str
    source_path: str
    target_path: str
    moved_documents: int = 0
    moved_folders: int = 0


class KnowledgeFolderSyncEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    sync_relative_path: str
    sync_digest: str
    index_status: str
    update_status: str


class KnowledgeFolderSyncResult(BaseModel):
    document_id: str
    status: Literal["queued", "unchanged"]


class IndexJobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    knowledge_base_id: str
    document_id: str
    filename: str
    # pending / running / succeeded / failed
    status: str
    error: str = ""
    chunk_count: int = 0
    attempts: int = 0
    created_at: UtcDatetime
    started_at: UtcDatetime | None = None
    finished_at: UtcDatetime | None = None
    input_source: Literal["original_file", "existing_text", "submitted_text"] | None = None


class OcrStatusRead(BaseModel):
    provider: str
    available: bool
    detail: str


class KnowledgeSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    limit: int = Field(default=4, ge=1, le=20)
    include_diagnostics: bool = False
    filters: KnowledgeSearchFilters | None = None


class KnowledgeSearchHit(BaseModel):
    # 本次结果内的引用编号（如 "[1]"），回答里用它标注来源
    citation: str = ""
    document: str
    document_id: str
    seq: int
    score: float
    text: str
    page_number: int | None = None
    section: str = ""
    # 命中子块的原文（text 可能是父段全文）。
    matched_text: str = ""
    parent_seq: int | None = None
    parent_reason: str = ""


class KnowledgeSearchHitDiagnostics(BaseModel):
    keyword_rank: int | None = None
    semantic_rank: int | None = None


class KnowledgeSearchDiagnostics(BaseModel):
    mode: Literal["lexical", "vector", "hybrid"]
    scanned_chunks: int
    indexed_candidates: int = 0
    vector_indexed_candidates: int = 0
    scan_truncated: bool
    scan_ms: float
    embedding_ms: float = 0
    ranking_ms: float = 0
    rerank_ms: float = 0
    rerank_status: Literal["disabled", "skipped", "applied", "fallback"] = "disabled"
    candidates: int = 0
    keyword_candidates: int | None = None
    semantic_candidates: int | None = None
    hits: list[KnowledgeSearchHitDiagnostics] | None = None


class KnowledgeSearchResponse(BaseModel):
    hits: list[KnowledgeSearchHit]
    count: int
    diagnostics: KnowledgeSearchDiagnostics | None = None


class KnowledgePassage(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    seq: int
    text: str
    page_number: int | None = None
    section: str = ""
    parent_seq: int | None = None


class KnowledgeChunkRead(KnowledgePassage):
    id: str


class KnowledgeChunkCorrection(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16000)]


class KnowledgeGraphStats(BaseModel):
    built: bool
    documents_total: int
    documents_ready: int
    documents_partial: int = 0
    documents_pending: int
    documents_failed: int
    entities: int
    relations: int


class KnowledgeGraphJobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    knowledge_base_id: str
    kind: str = "graph"
    status: str
    total_documents: int
    processed_documents: int
    total_chunks: int
    processed_chunks: int
    entity_count: int
    relation_count: int
    error: str = ""
    created_at: UtcDatetime
    started_at: UtcDatetime | None = None
    finished_at: UtcDatetime | None = None


class KnowledgeGraphStatus(BaseModel):
    job: KnowledgeGraphJobRead | None = None
    community_job: KnowledgeGraphJobRead | None = None
    stats: KnowledgeGraphStats


class KnowledgeGraphNode(BaseModel):
    id: str
    name: str
    type: str
    mentions: int
    degree: int
    community_key: str = ""
    community_title: str = ""


class KnowledgeGraphEdge(BaseModel):
    source: str
    target: str
    labels: list[str]
    weight: float


class KnowledgeGraphView(BaseModel):
    nodes: list[KnowledgeGraphNode]
    edges: list[KnowledgeGraphEdge]


class KnowledgeGraphSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    limit: int = Field(default=8, ge=1, le=50)
    max_hops: int = Field(default=2, ge=1, le=3)
    labels: list[str] = Field(default_factory=list, max_length=20)
    category: str = Field(default="", max_length=120)
    source: str = Field(default="", max_length=500)
    document_id: str = Field(default="", max_length=36)
    created_after: UtcDatetime | None = None
    created_before: UtcDatetime | None = None


class KnowledgeGraphEntityRead(BaseModel):
    id: str
    name: str
    type: str
    description: str = ""
    mentions: int = 0


class KnowledgeGraphRelationRead(BaseModel):
    source: str
    target: str
    label: str
    description: str = ""
    strength: float = 5.0
    document_id: str = ""
    chunk_id: str = ""
    hop: int = 1


class KnowledgeGraphChunkRead(BaseModel):
    chunk_id: str
    document_id: str
    document: str
    seq: int
    text: str


class KnowledgeGraphCommunityRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    kind: str
    community_key: str = ""
    title: str
    summary: str
    entity_count: int = 0
    relation_count: int = 0
    sensitivity: str = "L1"
    level: int = 0
    parent_key: str = ""
    entity_keys: list[str] = []
    document_ids: list[str] = []
    chunk_ids: list[str] = []
    score: float = 0
    chunks: list[KnowledgeGraphChunkRead] = []
    created_at: UtcDatetime


class KnowledgeGraphSearchResponse(BaseModel):
    entities: list[KnowledgeGraphEntityRead]
    relations: list[KnowledgeGraphRelationRead]
    chunks: list[KnowledgeGraphChunkRead]
    facts: list[str] = []
    communities: list[KnowledgeGraphCommunityRead] = []


class KnowledgeGraphEntityDetail(BaseModel):
    entity: KnowledgeGraphEntityRead
    relations: list[KnowledgeGraphRelationRead]
    chunks: list[KnowledgeGraphChunkRead]


class KnowledgeGraphAliasCreate(BaseModel):
    alias_name: str = Field(min_length=1, max_length=255)
    canonical_name: str = Field(min_length=1, max_length=255)


class KnowledgeGraphAliasRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    alias_name: str
    canonical_name: str
    alias_key: str
    canonical_key: str
    created_at: UtcDatetime


class KnowledgeGraphAliasSuggestion(BaseModel):
    name: str
    name_key: str
    type: str = "other"
    mentions: int = 0
    score: float = 0
    reason: str = "lexical"


class KnowledgeGraphAliasPreview(BaseModel):
    alias_name: str
    canonical_name: str
    alias_key: str
    canonical_key: str
    alias_mentions: int = 0
    canonical_mentions: int = 0
    alias_relations: int = 0
    self_loops: int = 0
    document_count: int = 0
    existing_alias: bool = False
    existing_canonical_key: str = ""
    would_create_cycle: bool = False


class KnowledgeGraphCoreferenceRequest(BaseModel):
    model: str = Field(default="", max_length=120)


class KnowledgeGraphCoreferenceGroup(BaseModel):
    canonical_name: str
    canonical_key: str
    alias_names: list[str] = []
    alias_keys: list[str] = []
