# 知识库优化需求

状态：**P0/P1/P2 已按本清单交付**（2026-12-19）。本文保留交付范围与验收条件；
已上线行为与接口见 [知识库实现说明](knowledge-base.md)。

> 实现口径：检索采用「基础扫描 + 关键词倒排 + 向量分桶索引」的跨库方案（SQLite / PostgreSQL /
> MySQL 通用），未引入 pgvector/HNSW；外部知识库提供推送式增量同步 API（`external_source` 为来源作用域，
> `external_id` 为幂等键），本地目录同步沿用既有文件夹同步接口。

## 现状与目标

系统已支持 Office 和扫描件导入、异步索引、检索测试、会话挂库和可点击的片段引用。Embedding 默认使用词面哈希，也可配置本地 ONNX 模型。当前检索在指定库内扫描有限数量的片段，且要求存在词面重合，这会漏掉使用同义表达的答案，也可能漏掉超出扫描上限的资料。上传原件在索引成功后清理，现有引用可查看命中片段及前后文。详见 [知识库实现说明](knowledge-base.md) 和 [索引队列](knowledge-index-queue.md)。

优先让用户搜到正确资料，并能判断漏召回发生在哪一步。随后让维护者修正索引内容，让读者从答案回到原件核对。每期沿用现有知识库、会话和 Agent 权限，升级后的索引可分批启用。

## P0 · 检索质量与索引

| 需求 | 验收 |
|---|---|
| 复用现有 Embedding Provider，保留本地哈希和 ONNX，增加可配置的远程后端。索引记录模型标识、维度和版本。 | 本地模式能离线完成导入和查询。远程模式有配置检查、批量提交和超时提示，失败时展示原因。切换模型时后台构建新索引，成功后切换，失败时旧索引仍可用。 ✅ 已实现：`remote_embedding.py`（OpenAI 兼容，HTTPS/批量/超时/维度校验）+ `knowledge_bases.embedding_model`。 |
| 增加关键词与语义两路召回，合并候选并支持可选 Rerank。对会话挂载的多个库统一执行权限过滤、去重、排序和上下文预算。 | 中文同义改写可走语义召回，编号和专有词可走关键词召回。越权片段不会进入重排服务、上下文或引用。关闭重排仍能返回排序后的结果。 ✅ 已实现：`hybrid.py`（BM25 + RRF）+ `rerank.py`。 |
| 支持索引化查询。PostgreSQL 部署评估 pgvector/HNSW，小规模部署继续使用现有本地路径。 | 用超过现有扫描上限的语料验证新增文档仍可命中。报告索引构建耗时、查询 P95 和 Recall@K，并在相同语料与硬件上比较各方案。 ✅ 已实现跨库方案：关键词倒排 + 向量分桶候选（`keyword_index.py` / `vector_index.py`）；pgvector/HNSW 未引入。 |
| 扩展现有检索测试，展示所用知识库、召回路径、阶段耗时和排名变化。 | 用户可单独运行检索并打开命中片段。诊断按权限显示，默认遥测不记录原文和查询正文。 ✅ 已实现：`include_diagnostics` + 检索测试「检索诊断」。 |

评审时先冻结一组标注了预期来源的真实查询，覆盖同义改写、精确编号、跨库、无答案和越权场景。上线前用同一批查询比较当前默认、ONNX、混合召回以及重排后的表现。发布门槛为越权命中为零、同义改写召回提升、精确匹配无回退。性能阈值在基线压测后确定。

参考 [FastGPT 检索架构](https://github.com/labring/FastGPT/blob/main/document/content/guide/dataset/dataset_engine.en.mdx) 和 [QAnything](https://github.com/netease-youdao/QAnything)。

## P1 · 文档治理与检索配置

- 提供分块大小、重叠和规则配置，保存前可预览。维护者可编辑片段、查看索引状态及失败原因，并重试单文档。验收时覆盖编辑后重新向量化、失败保留旧版本、重跑不产生重复片段。 ✅ 已实现：库级 `chunk_size` / `chunk_overlap`、`POST /knowledge-bases/{id}/chunk-preview`、片段修正与单文档重试。
- 增加标题、来源、类型、标签等文档元数据。检索支持按元数据过滤，并开放 Top-K、阈值和 Rerank 设置。验收时验证会话与检索测试使用相同的有效配置，过滤结果和空结果均可解释。 ✅ 已实现：标题包含、分类、来源、标签（全部命中）；Top-K 由请求 `limit` 控制，阈值与 Rerank 走全局配置。
- 增量同步和外部知识库 API 在本地文档治理稳定后交付。验收覆盖重复同步幂等、源文档更新和删除、失败重试，并明确外部结果的权限与引用处理。 ✅ 已实现：文件目录同步 + 外部推送式 `external_source`/`external_id` 增量同步（同摘要 `unchanged`、更新保留文档 ID、删除按 ID、审计、复用普通权限与引用）。

参考 [Dify 知识库文档](https://github.com/langgenius/dify-docs/blob/main/en/self-host/use-dify/knowledge/readme.mdx) 和 [MaxKB](https://github.com/1Panel-dev/MaxKB)。

## P2 · 复杂文档、原件与 Agent 使用体验

- 支持按库配置原件保留，在解析结果中记录页码、章节、表格等来源位置。验收覆盖文本与扫描混排 PDF、跨页表格和含图文档。引用可打开对应原件位置，旧版或已删除来源会显示明确状态，原件预览和下载沿用文档读取权限。
  > ✅ **原件保留已落地**（全局开关 `KNOWLEDGE_KEEP_ORIGINALS` + 下载 + 删除清理，见
  > [knowledge-originals.md](knowledge-originals.md)）；**按库配置**（`keep_originals` 三态覆盖）与
  > **页码/章节位置**（片段 `page_number` / `section`）也已落地。
- 在现有会话挂库与检索工具基础上，支持配置自动检索、Agent 按需检索和短文档全文注入。验收覆盖挂库范围、权限拒绝、上下文预算和引用回链。 ✅ 已实现：库级 `auto_retrieve`、`full_text_max_chars`，会话仍可用 `knowledge_search` 按需检索。

参考 [RAGFlow](https://ragflow.io/docs)、[Kotaemon](https://github.com/Cinnamon/kotaemon) 和 [Open WebUI Knowledge](https://docs.openwebui.com/features/workspace/knowledge/)。

## Octop 对标需求与开发顺序

1. **原件保留、预览和重解析**。先交付可选的原件保留、按权限下载及从原件重建索引，再把原件预览接到引用详情。验收覆盖旧文档无原件、替换失败继续读取旧原件、替换成功后切到新原件，以及删除后不可访问。参考 [Octop 文件服务](D:/github/HomeMind/src/octop/infra/knowledge/files.py)。
   > 进度：保留 / 按权限下载 / 删除清理 / 替换切换已落地（见 [knowledge-originals.md](knowledge-originals.md)）；
   > 「从原件重建索引」仍走现有 `reindex`（它还需要暂存区那份），原件只保证**输入还在**。
2. **远程 Embedding**。沿用 P0 的模型切换和重建索引要求，补齐供应商就绪检查、分批请求和失败提示。参考 [Octop Embedding](D:/github/HomeMind/src/octop/infra/knowledge/embed.py)。 ✅ 已实现。
3. **默认挂库与回合目录**。合并默认库和显式选择，去重并重新校验权限。工具说明只包含该回合获准访问的库名与描述。验收覆盖禁用默认库、重复挂载与权限撤销。参考 [Octop 默认库合并](D:/github/HomeMind/src/octop/infra/knowledge/default_open.py) 和 [工具提示](D:/github/HomeMind/src/octop/infra/knowledge/hint.py)。 ✅ 已实现；新增库级 `auto_retrieve=false` 可关闭确定性自动检索、保留目录与工具按需检索。
4. **库内目录与文档维护**。保留导入目录层级，支持建文件夹、文档重命名及文本文档创建和编辑。验收覆盖重名、非法路径、移动后引用稳定、编辑后索引刷新。参考 [Octop 文档服务](D:/github/HomeMind/src/octop/infra/knowledge/service.py)。 ✅ 已实现。

Office 兼容补项包括旧版 `.xls` 和 DOCX 嵌入式 `altChunk`。验收覆盖工作表顺序、嵌入内容顺序、损坏文件和解压限制。参考 [Octop 解析器](D:/github/HomeMind/src/octop/infra/knowledge/parse.py)。 ✅ 已实现：`.xls` 走 `xlrd`（工作表顺序/单元格上限）；DOCX `altChunk` 支持包内 HTML/TXT/RTF/嵌套 Office，外部引用一律跳过。

## 知识图谱（基础实体图已落地）

已交付按知识库显式构建的实体图：模型按片段抽取实体/关系，任务持久化并记录文档与片段进度，
支持节点/边视图、按实体名检索关系事实与证据片段；检索工具在命中时附带图谱结果。实现见
[知识库实现说明](knowledge-base.md) 的「知识图谱」一节。

已交付社区摘要与全局归纳：按关系图连通分量切社区，模型生成社区摘要与一条全局归纳，失败时
退化为结构化摘要；社区摘要带敏感度、来源文档和证据片段，已接入 `knowledge_search` 与会话自动
注入，并可生成 `[C]` 引用回链原文。摘要按输入摘要缓存，未变化的社区不再重复调用模型。图谱画布
支持社区着色、节点详情联动、搜索定位、布局持久化和 JSON 导出；图谱 API 统一按主体与文档敏感度
过滤，检索支持多跳、关系标签、来源/分类/文档/时间过滤和模糊/可选向量实体链接。仍不做完整
GraphRAG：没有多分辨率层级社区，也没有做专项对照实验。若真实问题需要更细的全局归纳，再以独立
实验比较基础混合检索与 GraphRAG 的答题质量、引用可追溯性、索引成本与查询延迟，再决定是否扩展。
[Microsoft GraphRAG](https://github.com/microsoft/graphrag)
