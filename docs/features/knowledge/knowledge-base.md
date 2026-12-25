# 知识库（RAG）

演进计划与验收标准见 [知识库优化需求](knowledge-base-roadmap.md)。
需要从公网批量收集资料时，可先用独立脚本
[standalone-crawler.md](../tools/standalone-crawler.md) 抓到本地，再导入知识库。

## 混合检索

设置 `KNOWLEDGE_RANKING=hybrid` 可启用混合检索。它将 BM25 与向量候选按排名融合，
保留只命中一路的结果。BM25 使用中文二元组、英文词和带分隔符的编号。
远程向量仍使用配置的最低相关度，本地 ONNX 向量使用 0.3。哈希向量分支仅对关键词候选评分。
混合模式显示的是融合分数。词面和混合模式会通过关键词索引额外召回基础扫描范围之外的候选，
包括中文二元组、英文词和编号。每库默认额外查询最多 100 个索引候选，使用
`KNOWLEDGE_KEYWORD_CANDIDATE_LIMIT` 调整，设为 0 可关闭补召回。索引遵循库权限和文档筛选，
文档更新、修正或删除时同一事务维护索引。升级迁移会回填已有片段，无需重传或重算向量。
在线 Embedding 与本地 ONNX 的向量检索可通过近似向量索引补充基础扫描之外的候选。
该索引按向量方向分桶，命中候选仍按完整向量计算余弦相似度，再参与混合排序或重排。
每库默认最多查询 100 个向量候选，使用 `KNOWLEDGE_VECTOR_CANDIDATE_LIMIT` 调整，
设为 0 可关闭向量补召回。本地 ONNX 使用向量检索时采用 0.3 的最低相关度。
向量索引有漏召回的可能。索引回填使用现有向量，无需调用供应商。

「检索测试」显示每条命中在关键词与向量分支的排名。展开「检索诊断」可查看扫描量、是否截断、
各路候选数，以及扫描、向量化和排序耗时。API 调用可通过 `include_diagnostics: true` 请求这些信息。

可在知识库文档列表中编辑「分类」和「来源」并添加「标签」，保存后无需重建索引。「检索测试」可按
分类/来源精确匹配、按标题（文档名）包含匹配、按标签筛选（传入的标签必须全部命中，多个条件取交集）。
过滤发生在候选扫描、向量排序和重排之前。API 使用
`PATCH /api/v1/knowledge-bases/{base_id}/documents/{document_id}/metadata` 更新字段，
使用搜索请求的 `filters.category`、`filters.source`、`filters.name_contains` 和 `filters.tags`
限定检索范围。

聊天输入框的「知识库 → 文档筛选」可为会话设置相同的条件。手选库与 Agent 默认库都受筛选，
Agent 主动调用 `knowledge_search` 也使用本轮保存的条件。新建、分叉和恢复会话会保留各自的
筛选设置，在运行期间修改会话只影响后续回合。会话 API 使用 `knowledge_filters` 整体更新条件，
传 `{}` 可清除筛选。

知识库支持按库覆盖切块配置：`chunk_size`、`chunk_overlap` 为空时沿用全局
`KNOWLEDGE_CHUNK_SIZE` / `KNOWLEDGE_CHUNK_OVERLAP`；保存前可用
`POST /api/v1/knowledge-bases/{base_id}/chunk-preview` 传入正文预览切块（只计算、不写库）。
切块按段落 → 句子 → 硬切，并在切块时识别 Markdown 标题与「第 N 章/节」标题，把章节路径记到
片段的 `section` 字段；PDF 同时保留 `page_number`。修改库级配置后，后续导入/重建索引生效。

## 父段索引

切块先在结构化边界上分出**父段**，再在父段内按 `chunk_size` 切成子块。标题条目、
同级列表项与操作步骤各自保留边界（列表项逐个成组），其余正文在
`max(1200, chunk_size)` 字符上限内合并。父段记录分组依据 `reason`：
`document`（全文开头）、`section`（标题/小节）、`item`（列表项）、`limit`（长度上限）。

父段全文存 `knowledge_chunk_groups`，子块通过 `parent_seq` 指向它，并记录开头属于上一块的
重叠字符数 `overlap_chars`；修正子块后按同组子块重新拼父段。旧索引没有 `parent_seq`，
仍按单块检索；重建索引后获得父段。

检索候选先按「库 + 文档 + 父段」聚合：组内最高分参与排序，命中顺序沿用重排后的首次出现
位置；结果 `text` 是父段全文，`matched_text` 是命中子块原文，`parent_seq` 与
`parent_reason` 说明分组位置与依据。引用编号仍按结果条数分配，点击引用定位到命中子块。
接口字段见 `POST /api/v1/knowledge-bases/{base_id}/search`；切块预览返回的
`KnowledgePassage` 也带 `parent_seq`。分组是确定性的结构规则，不做基于向量的主题切分。

文档列表的「查看分块」按顺序分页展示索引正文及 PDF 页码。有写权限的成员可修正单个片段，
服务只重算该片段的向量，并保留其位置和页码。修正产生新的片段 ID，旧版引用会提示不可用。
修正只写入当前索引。替换文档或重新解析会覆盖修正，整库重建向量会保留修正后的正文。
接口为 `GET /knowledge-bases/{base_id}/documents/{document_id}/chunks`
和 `PATCH /knowledge-bases/{base_id}/documents/{document_id}/chunks/{chunk_id}`，均位于 `/api/v1`。

桌面端「导入文件夹」保留相对目录和文件名，不同目录可存放同名文件。文档面板可切换全部文档、
根目录或子目录，并按页浏览。处于子目录时上传的文件和粘贴的新文档会加入当前目录。
「重命名」只更新文档显示名称，保留文档及片段 ID、索引和原件。历史文档沿用根目录。
「新建文件夹」可在当前目录保存空文件夹。文档行的「移动到目录」接受库内相对路径，留空移动到
根目录，目标不存在时自动创建。移动只更新目录，原文件、片段和引用继续可用。移动最后一个文档后，
原目录仍会保留。

## 跨知识库移动

文档和文件夹可以在知识库之间移动。文档行的移动对话框选择目标知识库与目标目录，文件夹行提供
「移动文件夹」入口；接口为
`POST /api/v1/knowledge-bases/{base_id}/documents/{document_id}/move` 与
`POST /api/v1/knowledge-bases/{base_id}/folders/move`。移动文件夹会连同子目录和空文件夹一起走，
保持相对层级。

移动不是复制：文档、片段、关键词索引、向量桶和索引历史一起改挂到目标库，两库的 `chunk_count`
同步更新。目标库必须与源库使用同一个嵌入实现，否则返回 409 并提示先对齐模型；系统知识库不能
作为移动目标；文档正在索引时拒绝移动。调用方需要对源库和目标库都有写权限，移动会写审计。

桌面端「同步本地文件夹」会预览新增、修改、未变化和本地已移除的文件，再按相对路径与 SHA-256
指纹提交变化项。下次选择同一本地文件夹和库内目标目录时复用同步记录。修改保留文档 ID，后台发布
新索引前仍可检索旧版本。首次同步单独建立追踪记录，之前手动导入的文档无法自动关联。
移除操作须勾选确认，只移除本同步来源的知识库文档。扫描不完整、无法读取文件或提交失败时跳过移除，
跳过的本地条目不会被当成已删除文件。同步不会把本地绝对路径发送给服务端。

外部系统可用 API Key（`write:agents`）按 `external_source + external_id` 推送文档：
`PUT /api/v1/knowledge-bases/{base_id}/external/documents/{external_id}` 幂等创建/更新纯文本，
重复推送相同正文返回 `unchanged`，内容变化则原地更新并重建该文档的分块与向量，文档 ID 保持不变；
`DELETE` 按同一外部 ID 移除；`GET /api/v1/knowledge-bases/{base_id}/external/documents` 列出该来源的
同步文档。外部文档仍落在普通知识库文档表，复用知识库读取权限、ABAC、敏感度、引用回链与审计；
索引中的文档返回 409，交由调用方重试。

通过粘贴文本创建的文档支持「编辑正文」。提交后后台重建分块与向量，成功时一次性发布新正文和
索引。更新失败会保留旧版本及草稿，可在编辑器继续修改或用「重试」重新提交。表格、PDF 和上传的
文件沿用替换文件流程。迁移会启用从未进入文件索引队列的已有文本；已有索引任务且来源无法区分的
旧文档不启用此入口。

## 跨库检索与默认库

在 Agent 编辑页配置「默认知识库」。每轮优先合并会话手选库，再追加 Agent 默认库，去重后最多
使用 5 个可读库。目录会把当前可读库的 ID、名称和描述提供给 Agent，供 `knowledge_search` 选库。
自动检索共用一次查询向量，在各库扫描所得片段上统一进行关键词和向量排名，去掉相同正文后取前
6 条注入。切换过 Embedding 但尚未重建的库会被跳过。

库级 `auto_retrieve=false` 时，该库仍出现在目录里供 Agent 调用 `knowledge_search`，但每轮不再
确定性地把片段塞进上下文。库级 `full_text_max_chars > 0` 且库内可检索文档总字数不超过该值时，
跳过检索，直接把这些文档全文注入上下文并用 `[F1]` 等编号标注来源；超过上限则自动退回检索。

## 在线 Rerank

开启 `KNOWLEDGE_RERANK_ENABLED=true`，配置 `KNOWLEDGE_RERANK_BASE_URL`（HTTPS API 前缀）、
`KNOWLEDGE_RERANK_API_KEY` 和 `KNOWLEDGE_RERANK_MODEL`。服务须接受
`POST /rerank` 的 `model`、`query`、`documents`、`top_n`，并返回
`results`，每项含原候选的零基 `index` 和 `relevance_score`。
查询和已授权的候选片段会发送到该服务。默认候选预算为 24 条，超时 5 秒，可通过
`KNOWLEDGE_RERANK_CANDIDATES` 和 `KNOWLEDGE_RERANK_TIMEOUT_SECONDS` 调整。
重排只调整顺序，检索测试仍显示初始召回分数和分支排名。服务报错或响应无效时保留初始排名，
检索诊断会注明降级。

## 知识图谱

平台为每个知识库提供可选的知识图谱：构建时按片段调用聊天模型抽取实体与关系，落库后可按
实体名检索关系事实和证据片段。`KNOWLEDGE_GRAPH_ENABLED` 默认开启，抽取模型用
`KNOWLEDGE_GRAPH_MODEL`，留空时复用 `MODEL_NAME`；后台 worker 的轮询间隔由
`KNOWLEDGE_GRAPH_TICK_SECONDS` 控制。

接口（均在 `/api/v1`）：

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/knowledge-bases/{base_id}/graph/build` | 排队构建；返回任务（202），同一库已有待办/运行中任务时复用 |
| GET | `/knowledge-bases/{base_id}/graph/status` | 最新任务与汇总：实体、关系、文档进度 |
| GET | `/knowledge-bases/{base_id}/graph` | 节点/边视图，支持 `search`、`limit`、`category`、`source`、`document_id`、时间范围过滤 |
| POST | `/knowledge-bases/{base_id}/graph/search` | 按提问匹配实体，支持多跳、关系标签、来源/分类/文档/时间过滤，返回事实、社区摘要与证据片段 |
| GET | `/knowledge-bases/{base_id}/graph/entities?name=` | 实体详情：相邻关系与证据片段 |
| GET / POST | `/knowledge-bases/{base_id}/graph/aliases` | 列出 / 设置实体别名（别名 → 规范实体） |
| GET | `/knowledge-bases/{base_id}/graph/aliases/suggestions?name=` | 按字面与可选向量相似度推荐合并候选 |
| POST | `/knowledge-bases/{base_id}/graph/aliases/preview` | 合并前预览：提及、关系、自环与影响文档数 |
| DELETE | `/knowledge-bases/{base_id}/graph/aliases/{alias_key}` | 删除一条别名规则 |
| GET | `/knowledge-bases/{base_id}/graph/communities` | 社区摘要与全局归纳列表 |
| POST | `/knowledge-bases/{base_id}/graph/communities/build` | 排队生成社区摘要（202） |

构建任务按文档和片段双口径记录进度（`total/processed_documents`、
`total/processed_chunks`），以及实体、关系计数；单片段失败不会拖垮整份文档，整份文档所有片段
失败时文档记为失败，任务仍会结束并在 `error` 里记录失败文档数。图谱按文档重建：替换某篇文档的
旧实体/关系。已有图谱的库在文档新建、索引完成、编辑或跨库移入时会自动排队重建；文档移出源库
会清掉它在源图谱里的行。文档删除随外键级联清理，不会留下孤儿图谱行。

片段抽取结果按「片段文本摘要 + 模型」缓存（`knowledge_graph_chunks`）：重建、重新索引或同一段文字
出现在另一篇文档里时先命中缓存，不再重复调用模型。提示词版本变化时会换摘要，旧缓存自然失效。

图谱检索匹配提问里出现的实体名（大小写、空白不敏感），支持精确实体名、别名、模糊匹配与可选的
向量实体链接（`KNOWLEDGE_GRAPH_VECTOR_LINKING_ENABLED`，默认关闭）。检索默认最多两跳，可用
`max_hops` 调整，支持按关系标签、文档分类/来源/文档 id 与时间范围过滤；结果按关系强度和跳数排序，
并返回证据片段。它不替代向量/关键词检索。`knowledge_search` 工具在开启图谱且命中时会附带
`graph` 字段，供模型结合关系事实和社区摘要作答。实体详情接口返回该实体的相邻关系与证据片段。

图谱的 `status`、`view`、`search`、`entities` 与社区摘要列表都在服务层按当前主体的可读级别上限
与文档 `sensitivity` 过滤；分类/来源/时间过滤也会先把可见文档收窄。图谱行本身不复制级别，而是
沿文档继承，因此 L2 成员看不到由 L3 文档生成的节点、证据片段或摘要。会话绑定时，关系事实和社区
摘要都会注入上下文（`graph_facts`、`community_summaries`），事实/摘要文本再过内容审核；带证据的
内容会生成 `[G]`/`[C]` 引用并随消息落库，回答里写出标签后可回链原文片段。图谱级别会并入
`KnowledgeBlock.sensitivity`，后续外发检查继续生效。

实体别名规则保存在 `knowledge_graph_aliases`：别名可指向规范实体，支持链式解析并拒绝成环。
新抽取落库前应用别名，查询阶段会把别名扩展到规范实体；别名变化后，已有图谱会排队重建。别名接口
支持相似实体推荐（字面 + 可选向量）与合并预览，预览会给出提及、关系、自环和影响文档数。

社区摘要按关系图的连通分量切社区（最多 12 个），每个社区保存 `sensitivity`、来源文档和证据片段；
全局归纳是根节点，社区是它的子节点。社区摘要行存 `input_digest`，再次构建时输入未变的社区直接
复用摘要，只有变化的社区和全局归纳会重新调用模型。摘要构建使用独立的 `communities` 任务类型，
进度沿用图谱任务；`/graph/status` 同时返回最近一次图谱任务与摘要任务。

前端图谱画布用节点/边视图做力导向布局，节点按社区着色并显示社区图例；节点可拖拽，布局位置保存在
浏览器本地存储；点选节点加载实体详情，检索命中实体时画布定位到该节点；支持导出 JSON 和重置布局。

## 在线 Embedding 配置

在后端环境中设置 `KNOWLEDGE_EMBEDDING_BACKEND=remote`，并配置
`KNOWLEDGE_REMOTE_EMBEDDING_BASE_URL`（供应商的 HTTPS API 前缀，例如
`https://api.openai.com/v1`）、`KNOWLEDGE_REMOTE_EMBEDDING_API_KEY`、
`KNOWLEDGE_REMOTE_EMBEDDING_MODEL`（Embedding 模型 ID）和
`KNOWLEDGE_REMOTE_EMBEDDING_DIMENSION`（供应商实际返回的维度）。
后端向该前缀下的 `/embeddings` 分批发送文档片段和检索问题。
查询按余弦相似度排序，可通过 `KNOWLEDGE_REMOTE_EMBEDDING_MIN_SCORE`
调整最低相关度，默认 0.3。密钥请通过部署环境注入。

切换后在知识库的文档面板点击「重建整库向量」，或调用
`POST /api/v1/knowledge-bases/{base_id}/reindex`。它同步重算已索引片段的向量，
保留片段 ID 与引用。全部向量生成成功后才提交切换。若服务失败或片段在重建期间发生变化，
此次重建不会提交。旧索引在切换完成前与新模型不匹配，检索会返回冲突提示。

> 对标：Octop 的 `infra/knowledge`（parse / chunk / embed / index / retrieve / citations / gate）
> 状态：**已实现（本地 OCR、索引队列、本地和在线 Embedding、可选混合检索）**

## 1. 要解决什么

Agent 只知道自己上下文里的东西。要它回答"我们公司的报销流程是什么"，
得把文档喂进去、切成块、建索引，运行时按问题检索出相关片段再交给模型。

## 2. 链路

```text
建库 → 导入文档 → 切块 → 向量化 → 存块
提问 → 向量化查询 → 全量扫描当前库 → 余弦排序 → 取 top-k → 作为工具结果回灌模型
```

- **切块**：先按段落，过长再按句子，句子还长就硬切；块间保留 `overlap` 字符重叠，
  避免答案正好落在切口两侧。
- **检索**：当前库内先做**词面门控**（至少共享一个中文二元组/英文词，否则直接丢弃），
  再排序。排序默认按**词面覆盖率**（`overlap / len(query_features)`），可解释、不受
  哈希向量维度噪声影响；配 `KNOWLEDGE_RANKING=vector` 可切换成余弦相似度。
- **为什么加门控**：本地哈希向量在短文本上有可观的随机相似度——实测无关查询
  （"今天天气怎么样"）也能拿到 0.14 的余弦，不加门控就会把噪音当命中。

## 3. 向量用的是本地实现（重要）

`local-hash-v1`：中文按字符二元组、英文按词做特征，SHA-256 映射到 1024 维并归一化。

**它是词面相似度，不是语义相似度。** "预算超支"能命中"预算管理"，但"报销流程"
命中不了"费用核销步骤"。这是刻意的取舍——先不引入 embedding 服务依赖，
把接口、切块、检索、工具接入全部做通；要语义能力时实现一个
`EmbeddingProvider` 并在 `get_embedding_provider()` 里返回即可。

换实现的代价：**维度必须与已有向量一致**，否则要重建索引。每个库记录了
`embedding_model`，就是给这件事留的线索。

## 4. 模型怎么用

注册内置工具 `knowledge_search`（注册 + 策略放行，和别的工具一样）：

```json
{
  "name": "knowledge_search",
  "execution_type": "builtin",
  "input_schema": {
    "type": "object",
    "properties": {
      "knowledge_base_id": {"type": "string"},
      "query": {"type": "string"}
    },
    "required": ["knowledge_base_id", "query"],
    "additionalProperties": false
  }
}
```

返回 `{"count": n, "hits": [{document, seq, score, text}]}`，直接进 tool 消息。
和子代理一样，它需要数据库会话，所以走网关的专用分支。

## 5. 引用标注与读取门

**引用（citations）**：检索结果按排名编号（`[1]`、`[2]`…），编号在排序**之后**分配，
所以它表达的是"这次结果里的第 n 条"。工具结果里带 `hint`，提示模型用 citation 标注来源：

```json
{"count": 2, "hits": [{"citation": "[1]", "document": "手册.txt", "seq": 0, "score": 0.5,
                       "text": "…"}],
 "hint": "回答时用 hits 里的 citation 标注来源，例如「先冻结非必要支出 [1]」。"}
```

**读取门（gate）**：`allowed_agent_ids` 为空表示所有 Agent 可读；非空则只有列出的
Agent 能通过工具检索。它**只约束模型侧**——租户成员在界面上检索全部知识库是合理的，
他们本来就能看到全部数据。

被门拦住的调用按**策略拒绝**处理（`policy_denied`），会被审计与指标计数，
且**不返回任何内容**（不是"返回空结果"——空结果会让模型以为自己查过了）。

## 6. 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/knowledge-bases` | 建库 |
| GET | `/knowledge-bases` | 列表（含 `chunk_count` / `embedding_model`） |
| DELETE | `/knowledge-bases/{id}` | 删库（连带文档与块） |
| POST | `/knowledge-bases/{id}/documents` | 导入纯文本文档（自动切块+向量化） |
| POST | `/knowledge-bases/{id}/documents/upload` | 上传文件导入（multipart，按扩展名解析） |
| GET | `/knowledge-bases/{id}/documents` | 文档列表 |
| DELETE | `/knowledge-bases/{id}/documents/{doc_id}` | 删文档（连带块） |
| POST | `/knowledge-bases/{id}/search` | 检索，返回 top-k 片段与分数 |
| POST | `/knowledge-bases/{id}/chunk-preview` | 按库级切块配置预览分块（不写库） |
| PUT | `/knowledge-bases/{id}/external/documents/{external_id}` | 外部来源幂等推送/更新文档 |
| DELETE | `/knowledge-bases/{id}/external/documents/{external_id}` | 按外部 ID 移除同步文档 |
| GET | `/knowledge-bases/{id}/external/documents` | 列出某外部来源的同步文档 |

## 6. 前端界面

「知识库」视图（侧栏第 8 项）：

- 左侧建库、列出各库（显示块数与向量实现），点选切换；
- 右侧导入纯文本文档、列出文档与块数、就地检索并展示命中片段与分数；
- 写操作跟 Agent 同一档权限（`write:agents`），只读角色看到禁用态而不是按钮消失。

首页卡片显示文档总数、可检索数、索引中和失败数。空库可从「添加资料」进入，失败数可打开失败文档筛选。支持上传文件、粘贴文本，桌面端也可从已有库导入本地文件夹。

库内「检索测试」展示命中排名、文档名称、相关度和片段。点击「查看上下文」可读取命中片段及相邻片段，接口沿用知识库读取权限。块数和嵌入模型保留在知识库详情中。

有可检索文档时，可选择获准使用该库的 Agent，再点「用此库对话」创建绑定该库的独立会话。会话绑定的检索片段用 `[K1]` 等编号标注，回答采用的编号会附带可点击的来源，跳回知识库查看命中片段和前后文。原片段被重建或删除后，旧引用会提示不可用。

对可检索文档可上传新版，或从当前文本重建索引。处理中原文档及索引照常服务。新版解析、切块和向量化成功后，正文与检索片段在同一次事务中切换，文档 ID 和显示名称保持不变。更新失败时旧版继续可检索，可用原上传文件重试或改传另一份文件。旧引用在切换前仍可打开，切换后按片段 ID 判断失效。

知识库详情的「索引任务历史」保留每个任务的输入来源和执行状态。来源包括原件、现有文本和提交的文本。升级前已完成且缺少来源数据的任务显示「输入来源未记录」。原件表示任务使用文件作为输入，OCR 是否执行取决于文件内容和解析流程。

新建时也可以选多份文件、选桌面本地文件夹或粘贴一份文本。创建前可移除预览中的文件，目录扫描会列出跳过项及原因。创建后打开文档列表，显示提交成功和失败的资料，支持只重试失败项。提交成功表示服务端已接收资料，能否检索仍以索引状态为准。创建表单的 Agent 选项控制 Agent 的检索范围，成员访问由知识库权限判定。

## 7. 扫描件 OCR

扫描版 PDF（没有文本层）和图片靠 OCR 识别。引擎是**可插拔**的，
由 `KNOWLEDGE_OCR_PROVIDER` 决定：

| 取值 | 引擎 | 说明 |
|---|---|---|
| `auto`（默认） | `local` | 依赖齐全就用本地引擎，否则退回去并说明原因 |
| `local` | rapidocr + pymupdf | **纯 wheel**，不需要任何系统级二进制 |
| `pytesseract` | 系统 tesseract | 已经装了 tesseract 的部署用它 |
| `disabled` | 无 | 明确关掉，扫描件失败时提示「怎么装」 |

选 `local` 的理由是**部署一致性**：Windows / Linux / slim 容器 / CI 装完依赖
就能跑，行为一致。`rapidocr` 自带 PP-OCRv6 的 ONNX 模型（约 30 MB），
装完即可离线识别，**不在导入期下载模型**。

**逐页回退**：混合型 PDF（文本封面 + 扫描正文）里，只有缺文本层的页才走 OCR；
OCR 出来的页与文本层的页**按页序拼回去**。整篇级判断会把扫描部分静默丢掉——
用户以为导入成功，搜不到内容。

三条护栏：

- **页数上限**（`KNOWLEDGE_OCR_MAX_PAGES`，默认 30）：5 MB 的上传上限挡不住
  500 页的扫描件，一页一秒就是好几分钟，队列会被它一个人堵住；
- **超时**（`KNOWLEDGE_INDEX_EXTRACT_TIMEOUT_SECONDS`，默认 300 秒）：
  OCR 卡在病态图片上时，没有超时整个索引队列会永久停在这一页；
- **不占住事件循环**：解析与 OCR 都是阻塞调用，在索引 worker 里放进
  `asyncio.to_thread`——一份 30 页的扫描件否则会把整个 HTTP 服务卡住几十秒。

引擎状态可查：`GET /api/v1/knowledge-ocr-status`。

## 8. 边界与已知限制

- 导入支持**粘贴纯文本**与**上传文件**（`.txt` / `.md` / `.csv` / `.log` / `.html` / `.pdf` /
  `.docx` / `.xls` / `.xlsx` / `.ppt` / `.pptx` / 图片）；Office 格式的抽取规则见
  [移植说明](office-knowledge-import.md)。`.doc` 等未列出的格式直接 415 拒绝，不做猜测；
  DOCX 的 `altChunk` 只读取包内部件（HTML/TXT/RTF/嵌套 Office），外部 `TargetMode=External`
  引用一律跳过，不发起网络或本地文件读取；
- 检索是**全量扫描**，单库超过 `KNOWLEDGE_MAX_SCAN_CHUNKS`（默认 5000）时结果会被截断；
- 前端不提供 Agent 与知识库的绑定关系管理（工具参数里的 `knowledge_base_id` 由调用方给）。

## 9. 实现位置

| 关注点 | 位置 |
|---|---|
| 切块 / 章节识别 | `backend/app/services/knowledge_base/chunking.py` |
| 外部知识库增量同步 | `backend/app/services/knowledge_base/external_sync.py`、`backend/app/api/v1/knowledge/external.py` |
| 向量与余弦 | `backend/app/services/knowledge_base/embeddings.py` |
| 建库/导入/检索 | `backend/app/services/knowledge_base/knowledge.py` |
| 文件解析（按扩展名分发） | `backend/app/services/knowledge_base/parsing.py` |
| OCR 引擎（local / pytesseract / disabled） | `backend/app/services/knowledge_base/ocr.py` |
| 索引队列与后台 worker | `backend/app/services/knowledge_base/index_jobs.py`、`index_worker.py` |
| 接口 | `backend/app/api/v1/knowledge/knowledge.py`、`knowledge_upload.py` |
| 工具接入 | `backend/app/services/tooling/core/gateway.py`（`knowledge_search` 分支） |
| 模型 | `KnowledgeBase` / `KnowledgeDocument` / `KnowledgeChunk` |
| 前端 | `frontend/src/features/knowledge/KnowledgePanel.tsx` `KnowledgePanel`、`frontend/src/App.tsx` 的「知识库」视图 |

## 10. 测试

- 切块：长文本被切开且不超长、短文本原样、空文本返回空；
- 向量：同文本向量一致且归一化、相关文本余弦高于无关文本；
- API：建库/列表/导入（块数落库）/检索命中/无命中为空/删文档连块/删库/权限/跨租户/404；
- 工具：`knowledge_search` 经网关执行，检索结果进入 tool 消息；库不存在时返回空结果而不报错；
- OCR（`tests/knowledge/test_knowledge_ocr.py`）：用 pymupdf 现造**真 PDF** 夹具
  （先画字 → 渲染成图 → 放进只有图的 PDF），跑通「没有文本层 →
  逐页标出缺文本层的页 → 真的识别出文字」；
  混合型 PDF 只把缺文本层的那一页交给 OCR，文本层那页留在结果里；
  页数超上限被拒；引擎选择（auto / local / disabled / 未知值）；
- 浏览器（`frontend/e2e/smoke.py`）：建库 → 导入文档 → 检索命中，走真实 UI。

