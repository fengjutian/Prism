# 产物内容检索 + 全文索引

> 对标对象：Octop「搜索」（`api/routers/search`）的产物内容检索与全文索引——
> 本仓功能清单里长期是 🟡「未接产物内容检索和全文索引」，
> 见 [octop-feature-inventory.md](octop-feature-inventory.md) §12 与 §14。
> 状态：**已实现**（产物落盘时建内容索引；子串召回 + SQLite FTS5 全文召回并存）
> 开关：模块级 `artifact_index.INDEX_ENABLED` / `artifact_index.FTS_ENABLED`，
> 默认开；接线到 config 后由 `settings.artifact_index_enabled` /
> `settings.artifact_fts_enabled` 决定（见 §4.4）。
> 目标版本：缺口补齐 W2（设计稿见 [gap-closing-plan.md](gap-closing-plan.md) §6.3）

## 1. 问题

工作区搜索搜不到产物**写了什么**，只搜得到产物**叫什么**。

`GET /api/v1/search?q=...` 的产物分支（`backend/app/services/workspace_search.py:78`）
只查 `ToolArtifact.path` 与 `ToolArtifact.tool_name` 两个元数据列。于是：

- 工具产出的 `exports/summary.txt` 里写着「采购上限十万元」，搜「采购上限」搜不到；
- 想找的是「哪份产物里提过蓝鲸项目」，只能一个目录一个目录点开看；
- 另一头，知识库文档是搜正文的（`backend/app/services/workspace_search.py:129`），
  两边的能力不对等。

而且所有匹配都是 SQLite 的 `LIKE`（`icontains`）——**没有全文索引**：
长查询既慢又召不全（多词但不相邻的正文命中不了）。

## 2. 根因

三件事叠在一起：

1. **产物只有元数据索引，没有正文。** `ToolArtifact` 记的是路径、大小、sha256，
   正文在文件里，而文件可能已经写进远端 `StorageBackend` / WebDAV——
   查询时现读拿不到内容，所以正文**必须在落盘那一刻**读出来（`backend/app/services/artifacts.py:147`）。
2. **匹配方式单一。** `icontains` 是子串匹配：它对中文和短查询友好，
   但「季度 … 营收」这种中间隔着别的词的查询永远匹配不上，
   而全文索引（按词匹配）能。
3. **没有可复用的落点。** 产物正文若另建一张 `artifact_chunks` 表，
   分块、召回、引用标注、读取门、向量化都要重写一遍。

## 3. 方案

### 3.1 落盘时建索引（`backend/app/services/artifact_index.py:109`）

`ArtifactStore.persist` 在把产物写进存储后、提交事务前调一次
`artifact_index.index_artifact`：

1. **解析**：复用知识库的解析器 `backend/app/services/knowledge_base/parsing.py:182`
   （txt / md / csv / log / rst / json / html / pdf / docx / xlsx）——
   **不另写一份解析逻辑**，同一个文件在知识库上传与产物索引里的判断必须一致；
2. **写全文索引行**：FTS5 虚表 `artifact_fts`（`backend/app/services/artifact_index.py:69`）；
3. **写系统库文档**：产物正文以 `KnowledgeDocument` 的身份进「产物索引（系统）」知识库，
   切块与向量化直接复用 `backend/app/services/knowledge_base/knowledge.py:61`。

索引失败**绝不影响产物落盘**：解析失败、依赖缺失、超限都只是跳过这个产物并记一条日志。

### 3.2 索引落点：把产物当知识库文档

每租户一个系统知识库（`KnowledgeBase.is_system=True`，列见
`backend/app/models/entities.py:329`），由 `artifact_index.ensure_system_base`
（`backend/app/services/artifact_index.py:151`）按当前租户惰性创建。
于是「产物内容检索」=「对系统产物库做知识库检索」：
引用标注、读取门、向量检索（`search_chunks`）全部现成，不用重写。

系统库装的是产物、不是用户上传的文档，所以**不出现在用户的知识库列表里**
（过滤在 `backend/app/services/knowledge_base/knowledge.py:242` 的 `list_visible_bases`，
列表接口接线见 §4.3），但**检索照常**——`search_chunks` 与 `knowledge_search` 工具
照样能搜到它的内容。

### 3.3 两条召回并存

| 召回 | 实现 | 强项 | 弱项 |
|---|---|---|---|
| 子串 | `lower(body) LIKE lower('%q%')`（`backend/app/services/artifact_index.py:294`） | 中文、短查询、部分词 | 多词不相邻命中不了 |
| 全文 | SQLite FTS5 `MATCH`（`backend/app/services/artifact_index.py:329`） | 多词、长查询、词不相邻 | 中文没有分词，整段中文是一个 token |

两者**刻意不互相替换**：FTS5 的 `unicode61` 分词器把「采购上限是十万元」整段当成
一个 token，搜「采购上限」命中不了；子串匹配能。反过来，正文里
「quarterly … revenue」中间隔着一堆词，子串匹配命中不了，FTS5 能。
合并入口是 `artifact_index.search_content`（`backend/app/services/artifact_index.py:367`），
差异由 `backend/tests/test_artifact_search.py` 钉住。

### 3.4 命中长什么样

工作区搜索里，产物正文命中是 `kind="artifact"` 的命中，`id` 是**产物 id**——
前端 `frontend/src/pages/SearchPage.tsx` 据此跳到产物中心并置顶该产物。
系统库里的产物文档**不出现在「知识库文档」分组**里：那份分组指向一个用户
看不到的知识库，跳过去是死路（`backend/app/services/workspace_search.py:129`）。

## 4. 边界

### 4.1 跨租户隔离

ORM 层（知识库、文档、产物）靠 `with_loader_criteria` 强制过滤；
FTS5 虚表不在 ORM 里，**每条查询都自己带 `tenant_id` 条件**，
并且 join `tool_artifacts`——产物行被删掉后不会留下孤儿命中。

### 4.2 解析不了的东西

| 类型 | 处理 |
|---|---|
| 压缩包、可执行文件等无解析器的类型 | 跳过，不报错 |
| 图片、扫描件 PDF（无文本层） | 跳过（`NeedsOcrError`），留了 OCR 的口子 |
| 伪装成文本的二进制 | 解析器 415 → 跳过，不报错 |
| 超过 `knowledge_max_upload_bytes` | 跳过（不把超大文件读进内存） |

### 4.3 需要接线的一处

`GET /api/v1/knowledge-bases`（`backend/app/api/knowledge_routes.py:89`）目前直接
`select(KnowledgeBase)`，系统库会出现在列表里。接线方式见交付报告。

### 4.4 开关

`backend/app/services/artifact_index.py:59` 定义了两个模块级开关，
`index_enabled()` / `fts_enabled()`（同文件 `:83` / `:88`）优先读 settings：

- `settings.artifact_index_enabled`（默认 `True`）：关掉后**产物搜索行为逐字节不变**
  （只搜路径 + 工具名），且不再建任何索引；
- `settings.artifact_fts_enabled`（默认 `True`）：关掉后只留子串召回。

settings 里没有这两个字段时，回落到模块级默认值——所以**不接线也能用**。

### 4.5 其它已知边界

- **备份不含产物索引**：`services/backup.py` 是按实体显式导出的，
  `tool_artifacts` 与 FTS5 虚表都不在其中（产物本身就没被备份，索引跟着一起没有）。
- **模型侧检索**：系统库可以搜，但 `knowledge_search` 工具要求显式传
  `knowledge_base_id`，目前没有把系统库 id 暴露给模型的入口。
- **中文召回靠子串**：FTS5 的 `unicode61` 不切中文，中文长查询走的是子串那条路。

## 5. 明确不做

- **不做中文分词**（jieba / ICU）：中文召回由子串匹配兜底，FTS5 只负责拉丁词的多词召回；
- **不用 FTS5 替换子串匹配**：两者的召回特性不同，短查询与中文靠子串；
- **不做向量召回接入工作区搜索**：向量检索仍在知识库那套机制里
  （`search_chunks` / `knowledge_search`），工作区搜索只走子串 + FTS5；
- **不做产物索引的重建 / 回填**：索引只在落盘那一刻建，
  历史上已存在的产物不会被补索引（需要的话得另写一个回填任务）；
- **不做 OCR**：图片与扫描件跳过，OCR 的口子留在解析器那一层
  （`NeedsOcrError`），不在产物索引里实现；
- **不改模型与迁移**：索引落点是现成的 `KnowledgeDocument` +
  `KnowledgeBase.is_system`，没有新表、没有新列；
- **不做产物删除联动**：目前没有产物删除接口，`artifact_index.remove_artifact`
  只是备好的清理入口。
