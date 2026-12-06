# 网页抓取（知识库爬虫）

> 对标：Firecrawl 的 `/crawl`、Crawl4AI，以及 Dify 的「网页同步」。
> 状态：**设计稿（P0 未动工；功能默认关闭）**。
> 关联：[web-search.md](../tools/web-search.md)（现有 `web_fetch`）、
> [knowledge-base.md](knowledge-base.md)（落库与检索）、
> [knowledge-index-queue.md](knowledge-index-queue.md)（索引队列）、
> [knowledge-originals.md](knowledge-originals.md)（原件保留的同类存储问题）。

## 1. 问题

平台现在能把公网内容**读进当前回合**，但不能**留下来**：

- `web_fetch` 抓一页正文，作为 tool 结果回灌给模型。会话结束就没了；
  下次要重新抓，检索也搜不到，引用只是一段 URL 文本。
- 用户想长期使用某个站点，只能自己逐页下载、再上传到知识库。
  多页站点无法一次导入，页面更新后也无从得知。
- Agent 做调研时反复抓同一批页面，每次都消耗网络、时间和上下文；
  调研报告里写的来源，无法回到平台内的正文核对。

结果就是：**联网能力有了，资料沉淀没有**。知识库仍然是「用户上传过的东西」，
而不是「这个团队查过、用过、核对过的东西」。

## 2. 根因

1. `web_fetch` 的职责边界是「给模型看一页」，它是只读工具，不写库
   （`backend/app/services/tooling/web_tools.py:417`）。
2. 知识库的导入入口只接受用户提供的字节或文本（上传、粘贴、文件夹同步），
   没有「从 URL 拉取」的路径（`backend/app/api/v1/knowledge/knowledge.py:233`）。
3. 多页抓取是**长任务**：需要队列、进度、取消、失败隔离和重试。
   一次工具调用装不下，也不该让模型在工具循环里等几分钟。
4. 文档表只有展示用的 `source` 字符串，没有可做去重与更新的稳定 URL。
   同一个页面抓两次就会变成两份互不相关的文档。

## 3. 方案

### 3.1 定位

新增**抓取任务（crawl job）**：用户给出一个或多个种子 URL，后台按深度抓取
同站页面，把每页正文写成知识库文档，再交给现有索引队列切块、向量化。
抓到的内容从此可检索、可引用、可重复更新。

抓取任务只负责「把公开网页变成知识库文档」，不做浏览器自动化：

| 能力 | 本功能 | 用什么 |
|---|---|---|
| 读公开静态页面 | ✅ | 本功能的抓取 worker |
| 执行 JS、点击、填表、登录态 | ❌ | `browser.*`（默认关闭） |
| 单页临时阅读 | ❌ | `web_fetch` |
| 把抓到的内容长期保存并检索 | ✅ | 本功能 + 知识库索引队列 |

### 3.2 端到端链路

```text
用户填种子 URL / Agent 调用接口
  → POST /knowledge-bases/{base_id}/crawl-jobs
  → 权限、配额、URL 语法、功能开关校验
  → knowledge_crawl_jobs (queued)
  → crawl_worker 原子认领 (running)
  → robots.txt → BFS 队列
  → fetch_http（SSRF / 出网策略 / 字节上限）
  → 编码识别 → 正文抽取 + 链接抽取
  → URL 规范化 → 站内过滤 → 去重
  → knowledge_documents（正文 + source_url）
  → knowledge_crawl_pages（来源、深度、HTTP 状态、指纹）
  → IndexJob（pending_text）→ index_worker → chunks / vectors
  → 现有 knowledge_search 可命中，引用回到文档
```

### 3.3 任务参数

| 参数 | 默认 | 上限 | 说明 |
|---|---|---|---|
| `seed_urls` | 必填 | 10 条 | 每条 http/https，最长 2048；同一任务可跨多个站 |
| `max_depth` | `1` | 3 | `0` 只抓种子；`1` 抓种子页里的链接；以此类推 |
| `max_pages` | `20` | 200 | 本任务最多**尝试抓取**的页面数，含失败页 |
| `same_origin_only` | `true` | — | 只跟随与种子同 scheme/host/port 的链接 |
| `include_patterns` | `[]` | 20 条 | 对完整 URL 做 `re.search`，命中任一才入队 |
| `exclude_patterns` | `[]` | 20 条 | 命中任一即跳过，优先级高于 include |
| `folder_path` | `""` | 1024 | 落库目录；空则 `web/<host>` |
| `category` | `网页抓取` | 120 | 写入文档分类，便于检索过滤 |
| `update_existing` | `true` | — | 已存在同 URL 文档时，内容变化则更新 |
| `name` | 空 | 120 | 任务显示名；空则用首个种子的 host |

`max_depth` / `max_pages` 还受部署级配置封顶（见 §6）。**页面预算在「尝试抓取」
时扣减**，不是发现链接时扣减；否则一个充满站外链接的页面会把预算瞬间吃光。

种子 URL 是用户的显式意图，**不受 include/exclude 过滤**；两个正则只作用于
从页面里发现的链接。`same_origin_only=true` 时，多个种子各自限定在自己的
scheme/host/port 内，不会因为任务里有另一个种子就互相放行。

### 3.4 抓取

复用现有的 `fetch_http`（`backend/app/workflows/http_node.py:149`），不另写一套
HTTP 客户端：

- 只允许 http/https，拒绝 URL 里的 userinfo；
- 默认拒绝环回 / 私网 / 链路本地 / 云元数据地址，并对解析结果与真实对端复核；
- 不自动跟随跳转。抓取器**手动**跟随最多 3 跳，且每一跳重新做 URL 校验与
  SSRF 检查；只允许「同 host 的 http→https 升级」，host 变化或 https→http
  降级一律拒绝（避免「公网 URL 302 到内网」）；跳转后的最终 URL 才用于
  `canonical_url` 与 `source_url`；
- 出网前过 `data_egress.check_destination("web", origin)`
  （`backend/app/services/governance/data_egress.py:120`），与模型调用共用同一套
  租户出网白名单；
- 单页响应字节上限、总字节预算、超时都由配置控制。

请求头只带 `User-Agent`（可配置，默认标识 `PrismCrawler/1.0`）和 `Accept`。
**不带 Cookie、不带 Authorization、不带用户浏览器指纹**。需要登录态的内容
不属于本功能的范围。

### 3.5 编码与正文抽取

`fetch_http` 目前把响应按 UTF-8 解码（`errors="replace"`），这对中文站点不够：
GBK/GB18030 页面会变成乱码。P0 给 `fetch_http` 增加一个**可选的** `include_raw`
返回值（默认关闭，现有调用方行为不变），抓取器按以下顺序解码：

1. 响应头 `Content-Type` 的 `charset`；
2. HTML 前 4 KB 里的 `<meta charset>` / `http-equiv="Content-Type"`；
3. 严格 UTF-8；
4. GB18030（覆盖 GBK/GB2312）；
5. 最后才 `utf-8, errors="replace"`。

正文抽取沿用 `web_tools.html_to_text()`（`backend/app/services/tooling/web_tools.py:332`）：
丢掉 `script` / `style`，块级标签换行，标题单独抽出。P0 **不引入正文可读性库**，
因此导航、页脚、推荐位仍可能被带进索引；这是已知取舍，P1 再评估
（trafilatura / readability 之类会增加依赖与部署面）。

链接抽取另写一个 `HTMLParser`：只收 `<a href>`，用 `urljoin` 解析相对地址，
丢弃 `javascript:` / `mailto:` / `tel:` / 纯锚点，统一去 fragment。

### 3.6 robots.txt 与限速

- 每个 origin 在一次任务内只取一次 `robots.txt`，按 `User-Agent: PrismCrawler`
  解析 `Disallow` / `Allow` / `Crawl-delay`；
- `404` / `410` 视为「无限制」；`401` / `403` 视为「全站禁止」；
  `5xx` 或网络失败**放行但记 warning**（抓取是用户显式发起的，不能因为对方
  robots 临时 500 就永远不可用）；
- `Crawl-delay` 生效，但封顶 5 秒；没有声明时按部署配置
  `KNOWLEDGE_CRAWL_PER_HOST_DELAY_SECONDS`（默认 1 秒）；
- 默认开启 `KNOWLEDGE_CRAWL_RESPECT_ROBOTS=true`。关掉它是运维的显式决定，
  不是默认行为。

限速是**每 host 串行 + 最小间隔**，不是全局并发拉满。P0 的限速状态在进程内，
多副本部署各自计数；要全局公平限速需要 Redis，放到 P1。

### 3.7 URL 规范化与去重

同一个页面常以多种 URL 出现：带 `#anchor`、带 `utm_*`、大小写 host、默认端口、
参数顺序不同。抓取前统一规范化，作为**唯一键**：

- scheme / host 小写，去掉默认端口（`:80` / `:443`）；
- 去掉 fragment；
- 去掉跟踪参数：`utm_*`、`gclid`、`fbclid`、`spm`、`ref`；
- 剩余 query 按参数名排序（同名参数保持相对顺序）；
- 路径不做多余归一化（不合并 `//`、不去尾斜杠）——改了路径可能请求到另一个资源。

**已知取舍**：排序 query 对极少数「参数顺序有语义」的站点可能改变请求结果。
如果真实站点出现这个问题，P1 增加 `preserve_query_order` 开关，而不是现在
把规范化做得更激进。

去重分两层：

| 层 | 键 | 作用 |
|---|---|---|
| 任务内 | `(job_id, canonical_url_hash)` 唯一 | 同一任务不重复抓同一页 |
| 库内 | `(knowledge_base_id, source_url_hash)` 查询 | 重复任务不产生第二份文档 |

两个 `*_url_hash` 都是 `sha256(canonical_url)` 的十六进制。**为什么不直接给
URL 列建索引**：MySQL 的 utf8mb4 索引有长度限制，`job_id + 2048 字符 URL`
的组合索引会超限；哈希列固定 64 字符，SQLite / PostgreSQL / MySQL 行为一致。
哈希只用于定位，命中后仍要比较 URL 原文，避免理论上的碰撞误判。

正文再取 `sha256(规范化后的正文)`。**同 URL 且同指纹 → 跳过（unchanged）**，
不重新切块、不重新向量化；同 URL 但指纹变了 → 走更新路径。

### 3.8 落库：到底存在哪

「存到本地」在 Prism 里对应四份持久化数据：

| 数据 | 位置 | 是否必需 |
|---|---|---|
| 正文 | `knowledge_documents.content`（SQLite / PostgreSQL） | ✅ 必需 |
| 来源与抓取元数据 | `knowledge_crawl_pages` | ✅ 必需 |
| 切片与向量 | `knowledge_chunks` / `knowledge_chunk_terms` / 向量桶（由索引队列生成） | ✅ 必需 |
| 原始 HTML 快照 | StorageBackend，key `knowledge-crawl/<tenant>/<base>/<job>/<sha16>.html` | P1 可选 |

正文是检索与引用的依据；`knowledge_crawl_pages` 记录 URL、深度、HTTP 状态、
标题、指纹、抓取时间和对应文档 ID，用来回答「这份资料从哪来、什么时候抓的、
当时是否成功」。原始 HTML 不是 P0 的交付项：它占空间、需要处理 XSS 与清理，
而且对 RAG 没有直接价值。P1 再以独立快照形式提供，不混进「文档原件」语义。

新文档的字段：

- `name`：页面 `<title>` 清洗后截断 200；没有标题则取路径最后一段，再退化成 host；
- `folder_path`：任务的 `folder_path`，空则 `web/<host>`；
- `category`：任务分类；
- `source`：host（展示与检索过滤用，可被用户修改）；
- `source_url`：规范化 URL（新增列，去重与回链用，不暴露给用户编辑）；
- `source_url_hash`：`sha256(source_url)`（新增列，索引与去重查询用）；
- `source_kind`：`web`（新增列，区分上传 / 粘贴 / 文件夹同步 / 网页）；
- `content`：抽取后的正文；
- `editable_text=false`：网页正文不在平台内直接编辑，避免下次抓取覆盖用户修改；
- `index_status=pending`：交给索引队列，成功后变 `ready`。

### 3.9 索引

抓取 worker **不自己切块**。它只做「发现 → 抓取 → 抽正文 → 建文档 + 入队」，
切块与向量化仍由现有 `index_worker` 完成（`backend/app/services/knowledge_base/index_worker.py:90`）：

```python
document = KnowledgeDocument(..., content=text, index_status="pending", editable_text=False)
db.add(document)
db.flush()
enqueue_index_job(db, document=document, filename=page_name, pending_text=text)
```

`pending_text` 让索引 worker 跳过「读原件」的路径，直接按正文切块
（`backend/app/services/knowledge_base/index_jobs.py:188`）。这样：

- 抓取延迟与索引延迟解耦，抓 50 页不会把 HTTP 服务卡住；
- 复用索引队列的失败重试、超时、原子认领和 `attempts` 记录；
- `KNOWLEDGE_INDEX_ENABLED=false` 时创建抓取任务直接 `409`，而不是产生
  一批永远 `pending` 的文档。

任务状态里的 `saved` 表示**文档已创建且已入队**，不表示已可检索。
前端文案必须区分「已保存」「索引中」「可检索」，否则用户会以为抓完就能搜。

### 3.10 更新与幂等

| 场景 | 行为 |
|---|---|
| 同 URL、同正文指纹、文档 `ready` | 跳过，`skip_reason=unchanged` |
| 同 URL、同正文指纹、文档 `pending` / 正在更新 | 跳过，`skip_reason=document_busy` |
| 同 URL、同正文指纹、文档 `failed` | 跳过，`skip_reason=document_failed`；用户可在文档面板重试索引 |
| 同 URL、正文变化、`update_existing=true` | 保留文档 ID，`begin_document_update` 后入队新索引 |
| 同 URL、正文变化、`update_existing=false` | 跳过，`skip_reason=duplicate` |
| 文档被用户删除后再抓 | 视为新文档，重新创建 |

更新复用现有「先发布旧索引、成功后原子切换」的语义：新正文与切片在同一次
事务里切换，失败时旧版本继续可检索。**Web 文档的文档 ID 不变**，已有引用
在切换前仍可打开；切片 ID 会变，这是现有更新路径的既有行为。

崩溃恢复：worker 启动时把 `running` 的任务改回 `queued`、把 `fetching` 的页面
改回 `pending`，然后重新走一遍。重复抓取不会产生重复文档——去重键和正文
指纹会兜住。

> P0 假设**每个数据库只跑一个抓取 worker**，与索引 worker 的现有约束一致
> （`backend/app/main.py:130` 只在进程内启动一个循环）。多副本同时启动时，
> 「启动即 requeue」会互相抢任务；多副本需要租约锁或外部队列，放到 P2。



### 3.11 状态机

任务状态：

```text
queued ──► running ──► succeeded
              │   ├──► partial
              │   ├──► failed
              └──► cancelled
```

| 状态 | 条件 |
|---|---|
| `queued` | 已创建，未被认领 |
| `running` | worker 正在抓 |
| `cancelled` | 收到取消，且已停止；已保存的文档保留 |
| `failed` | `saved == 0` 且至少一个页面失败，或任务级错误（如总字节预算耗尽） |
| `partial` | `saved > 0` 且 `failed > 0` |
| `succeeded` | 其余情况（包括「全部是重复页，0 新增」） |

页面状态：`pending` / `fetching` / `saved` / `skipped` / `failed`。
`skipped` 带 `skip_reason`，`failed` 带 `error`；两者都不影响其他页面继续抓。

计数器：`discovered` / `fetched` / `saved` / `skipped` / `failed`。
`discovered` 是入队去重后的 URL 数，可能大于 `max_pages`（预算只限制尝试抓取）。

## 4. 数据模型

新增两张表，`TenantScoped` 提供 `tenant_id` 与租户过滤。Alembic 迁移新增
revision，SQLite / PostgreSQL 都要能跑。

### 4.1 `knowledge_crawl_jobs`

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | String(36) PK | UUID |
| `knowledge_base_id` | FK → knowledge_bases，CASCADE，索引 | 目标库 |
| `name` | String(120) | 任务显示名 |
| `status` | String(20)，索引 | 见 §3.11 |
| `seed_urls` | JSON | 规范化后的种子列表 |
| `max_depth` | Integer | 0–3 |
| `max_pages` | Integer | 1–部署上限 |
| `same_origin_only` | Boolean | 默认 true |
| `include_patterns` | JSON | 正则字符串列表 |
| `exclude_patterns` | JSON | 正则字符串列表 |
| `folder_path` | String(1024) | 落库目录 |
| `category` | String(120) | 文档分类 |
| `update_existing` | Boolean | 默认 true |
| `discovered` / `fetched` / `saved` / `skipped` / `failed` | Integer | 计数器 |
| `total_bytes` | Integer | 已下载字节数，用于总预算 |
| `cancel_requested` | Boolean | 取消标志，worker 在页间检查 |
| `error` | Text | 任务级错误 |
| `created_by` | String(64) | 创建人 |
| `created_at` / `started_at` / `finished_at` | DateTime(tz) | 时间 |

### 4.2 `knowledge_crawl_pages`

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | String(36) PK | UUID |
| `job_id` | FK → knowledge_crawl_jobs，CASCADE，索引 | 所属任务 |
| `knowledge_base_id` | String(36)，索引 | 冗余，便于按库查来源 |
| `url` | String(2048) | 实际请求的 URL |
| `canonical_url` | String(2048) | 规范化 URL |
| `canonical_url_hash` | String(64) | `sha256(canonical_url)`，索引列 |
| `depth` | Integer | 距种子的跳数 |
| `status` | String(20) | pending / fetching / saved / skipped / failed |
| `http_status` | Integer nullable | 最后一跳状态码 |
| `content_type` | String(120) | 响应类型 |
| `title` | String(200) | 页面标题 |
| `content_sha256` | String(64) | 抽取后正文的指纹 |
| `bytes` | Integer | 下载字节数 |
| `document_id` | FK → knowledge_documents，SET NULL | 对应文档；文档删除后保留来源记录 |
| `skip_reason` | String(40) | 跳过原因 |
| `error` | Text | 失败原因（已脱敏） |
| `fetched_at` | DateTime(tz) nullable | 抓取完成时间 |
| `created_at` | DateTime(tz) | 入队时间 |

索引与约束：

- `UNIQUE (job_id, canonical_url_hash)`：任务内不重复；
- `INDEX (tenant_id, knowledge_base_id, canonical_url_hash)`：库内去重查询；
- `INDEX (job_id, status)`：进度统计。

### 4.3 `knowledge_documents` 新增列

| 列 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `source_url` | String(2048) | `""` | 网页的规范化 URL；上传 / 粘贴文档为空 |
| `source_url_hash` | String(64) | `""` | `sha256(source_url)`，去重索引列 |
| `source_kind` | String(20) | `""` | `web` / `upload` / `text` / `folder_sync`；老数据回填空 |

`INDEX (tenant_id, knowledge_base_id, source_url_hash)` 支持去重查询，命中后
再比较 `source_url` 原文。不复用现有 `source`：它是用户可编辑的展示字段
（最长 500），既不稳定也不该被程序覆盖。

## 5. 接口

全部挂在 `/api/v1` 下，与知识库现有路由同一套权限与错误契约。

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/knowledge-bases/{base_id}/crawl-jobs` | 创建任务，`202` |
| GET | `/knowledge-bases/{base_id}/crawl-jobs` | 任务列表（分页） |
| GET | `/knowledge-bases/{base_id}/crawl-jobs/{job_id}` | 任务详情 |
| GET | `/knowledge-bases/{base_id}/crawl-jobs/{job_id}/pages` | 页面列表（按状态筛选、分页） |
| POST | `/knowledge-bases/{base_id}/crawl-jobs/{job_id}/cancel` | 请求取消，`202` |

### 5.1 创建

```jsonc
POST /api/v1/knowledge-bases/kb_123/crawl-jobs
{
  "seed_urls": ["https://example.com/docs"],
  "max_depth": 1,
  "max_pages": 20,
  "same_origin_only": true,
  "include_patterns": ["/docs/"],
  "exclude_patterns": ["/docs/login"],
  "folder_path": "web/example.com",
  "category": "竞品资料",
  "update_existing": true,
  "name": "example.com 文档"
}
```

响应 `202`：

```jsonc
{
  "id": "job_123",
  "knowledge_base_id": "kb_123",
  "status": "queued",
  "seed_urls": ["https://example.com/docs"],
  "counts": {
    "discovered": 1, "fetched": 0, "saved": 0,
    "skipped": 0, "failed": 0
  },
  "created_at": "2026-12-06T16:00:00+00:00"
}
```

校验失败返回 `422`（URL 非法、正则非法、超过上限、目录非法）。
相同 `base_id + seed_urls` 已有 `queued/running` 任务时返回 `409`，
避免用户连点两次产生两个并行任务。

### 5.2 列表与详情

`GET .../crawl-jobs?limit=20&offset=0&status=running` 返回 `Page[CrawlJobRead]`，
按创建时间倒序。详情额外带 `error`、`started_at`、`finished_at`。

`GET .../{job_id}/pages?status=failed&limit=50&offset=0` 返回
`Page[CrawlPageRead]`，字段见 §4.2，并附 `document_name` 与
`document_index_status`（联表读取，便于前端显示「已保存 / 索引中 / 可检索」）。

### 5.3 取消

`POST .../{job_id}/cancel` 只置 `cancel_requested=true`：

- `queued`：直接改 `cancelled`，不启动；
- `running`：worker 在下一页开始前停止，当前页允许完成；
- 终态：`409`，幂等返回当前状态。

已保存的文档**不删除**。取消不是回滚；要撤回内容，走现有文档删除。

### 5.4 权限、审计与错误

| 操作 | 权限 |
|---|---|
| 创建 / 取消 | `WRITE_AGENTS` + `abac.enforce(action="write", resource_type="knowledge_base")` |
| 列表 / 详情 / 页面 | `READ` + `abac.enforce(action="read")` |

- 功能关闭：所有抓取端点 `404`「网页抓取未启用」（与连接器等默认关闭功能一致），
  前端从降级看板 `knowledge.crawl` 读取状态并隐藏入口；
- 索引队列关闭：创建返回 `409`；
- 同租户活跃任务超限：`429`；
- 页面级失败**不**让接口报错，写进页面记录；
- 审计：`knowledge.crawl.create` / `knowledge.crawl.cancel`，detail 只记
  `knowledge_base_id`、`job_id`、种子 host、深度与页数上限，**不记完整 path/query**
  （URL 里可能有一次性 token）。抓取每个页面不单独写审计，避免噪声。

## 6. 配置

| 变量 | 默认 | 说明 |
|---|---|---|
| `KNOWLEDGE_CRAWL_ENABLED` | `false` | 总开关；关闭时端点 404、worker 不启动 |
| `KNOWLEDGE_CRAWL_MAX_DEPTH` | `3` | 部署允许的最大深度，任务参数不得超过 |
| `KNOWLEDGE_CRAWL_MAX_PAGES` | `200` | 单任务页数上限 |
| `KNOWLEDGE_CRAWL_MAX_SEEDS` | `10` | 单任务种子上限 |
| `KNOWLEDGE_CRAWL_TIMEOUT_SECONDS` | `15` | 单页请求超时 |
| `KNOWLEDGE_CRAWL_MAX_BYTES_PER_PAGE` | `2097152`（2 MB） | 单页下载上限 |
| `KNOWLEDGE_CRAWL_MAX_TOTAL_BYTES` | `104857600`（100 MB） | 单任务总下载预算 |
| `KNOWLEDGE_CRAWL_PER_HOST_DELAY_SECONDS` | `1.0` | 每 host 最小请求间隔 |
| `KNOWLEDGE_CRAWL_MAX_REDIRECTS` | `3` | 手动跟随跳转上限 |
| `KNOWLEDGE_CRAWL_RESPECT_ROBOTS` | `true` | 是否遵守 robots.txt |
| `KNOWLEDGE_CRAWL_USER_AGENT` | `PrismCrawler/1.0` | 请求 UA；生产建议带上部署方联系地址 |
| `KNOWLEDGE_CRAWL_MAX_ACTIVE_JOBS_PER_TENANT` | `1` | 每租户并行任务上限 |
| `KNOWLEDGE_CRAWL_WORKER_TICK_SECONDS` | `1.0` | worker 轮询间隔 |
| `KNOWLEDGE_CRAWL_KEEP_HTML` | `false` | P1：是否保留原始 HTML 快照 |
| `KNOWLEDGE_CRAWL_JOB_RETENTION_DAYS` | `90` | P1：任务/页面记录保留天数 |

复用 `WEB_ALLOWED_HOSTS` 作为主机白名单；为空时只拦私网。抓取器不另设一套
主机白名单，避免「`web_fetch` 能抓、爬虫不能抓」的割裂。

降级看板新增 `knowledge.crawl` 能力：关闭时 `DISABLED`，开启但索引队列关闭时
`DEGRADED`，正常时 `AVAILABLE`。

## 7. 安全与边界

### 7.1 网络

- **SSRF**：复用 `fetch_http` 的校验；跳转逐跳复核；DNS 解析结果与真实对端都检查；
- **出网策略**：`data_egress.check_destination("web", origin)`；租户白名单开启时，
  未授权目的地直接 403，不发请求；
- **协议**：只允许 http/https；拒绝 URL 里的 userinfo；非默认端口不额外拒绝，
  但同样要过私网与对端检查；
- **资源**：单页字节、总字节、页数、深度、超时、每租户活跃任务数、每 host
  请求间隔全部有上限；P0 每任务页级串行，不引入页级并发；
- **停止**：取消在页间生效；总预算耗尽时任务以 `partial`/`failed` 结束并写明原因。

### 7.2 内容

- 抓到的 HTML 只做文本抽取，**不执行脚本、不渲染、不内联到页面**；
- P1 保留的原始 HTML 必须作为 `application/octet-stream` 附件下载，
  不能以 `text/html` 内联返回，且加 `X-Content-Type-Options: nosniff`；
- 网页正文可能包含针对模型的提示注入。它进入知识库后仍是**资料**，不是指令；
  P1 在检索结果里带「来源：网页」标记，提示模型不要执行正文里的指令；
- 错误信息只保留状态码与简短原因，不回显响应正文（可能含密钥或个人信息）；
- 日志只记 host、状态码、字节数和 job/page id，不记完整 query。

### 7.3 合规

- 默认遵守 robots.txt，默认每 host 1 秒 1 次；
- 功能默认关闭，由运维显式开启；开启即表示部署方接受出网与存储成本；
- 不提供登录绕过、验证码绕过、反爬对抗。抓不到就记失败，不模拟浏览器；
- 抓取内容的版权与使用范围由部署方负责；平台只提供技术能力与来源记录。

### 7.4 租户与权限

- 两张新表都是 `TenantScoped`，查询自动带 `tenant_id`；
- 创建者必须对目标知识库有写权限；只读成员可以看任务与页面，但不能创建/取消；
- 跨租户 URL 去重不共享：同一个 URL 在两个租户各存一份，互不可见。

## 8. 前端

入口放在知识库文档面板的工具条，与「上传文件」「导入文件夹」并列：

- **「抓取网页」按钮**：打开 `KnowledgeCrawlDialog`。字段按 §3.3 分组：
  URL 多行输入（一行一个）、深度、页数、同站开关、目录、分类、是否更新已有；
  高级区放 include/exclude 正则。提交前做前端校验，但服务端仍是唯一权威；
- **任务卡片 / 抽屉**：显示状态、进度条、计数（发现 / 已保存 / 跳过 / 失败）、
  开始与结束时间；运行中每 2 秒轮询一次，终态停止；
- **页面表**：URL（截断显示，外链新窗口）、深度、状态、HTTP、标题、对应文档、
  跳过原因 / 错误；失败行可展开看完整原因；
- **取消**：二次确认，说明「已保存的文档不会删除」；
- **空态与关闭态**：功能关闭时按钮不显示（从 `/operations/degradations` 读
  `knowledge.crawl`）；索引队列关闭时按钮禁用并提示原因；
- **响应式**：任务详情在窄屏改为全屏抽屉；页面表只保留 URL、状态、文档三列。

组件建议新增 `KnowledgeCrawlDialog.tsx` / `KnowledgeCrawlJob.tsx`，
在 `frontend/src/features/knowledge/KnowledgePanel.tsx` 接入；API 客户端沿用
现有知识库请求封装。不要在 `KnowledgePanel.tsx` 里继续堆逻辑——它已经接近 70 KB。

## 9. 验收

1. 一个种子、深度 1、同站、页数 5：只抓同 origin 页面，文档数量 ≤ 5，
   每篇 `source_url` 正确，索引完成后 `knowledge_search` 能命中正文。
2. 同一页面以 `#anchor`、`?utm_source=x`、大小写 host、默认端口四种形式出现：
   只产生一篇文档。
3. 重跑同一任务：未变化页面全部 `skipped/unchanged`，新增 0 篇；
   修改一页后重跑：该页文档 ID 不变，正文与切片更新，其余页跳过。
4. 私网 / 环回种子在创建或抓取时被拒，且没有发出网络请求；
   公网 302 到 `127.0.0.1` 被拒，任务/page 记录原因。
5. `robots.txt` 禁止的路径被跳过，`skip_reason=robots_disallowed`；
   其他页面继续抓。
6. 任务进行中点取消：在一个页面内停止，状态 `cancelled`，已保存文档仍可检索。
7. 单页超时 / 500 / 非 HTML：该页 `failed` 或 `skipped`，任务 `partial`，
   其他页面不受影响。
8. `KNOWLEDGE_CRAWL_ENABLED=false`：端点 404；`KNOWLEDGE_INDEX_ENABLED=false`：
   创建 409；无写权限：403；跨租户看不到任务与文档。
9. `max_pages` / 总字节预算生效：达到上限后停止，状态与原因可解释。
10. 中文 GBK 页面、带 `<meta charset>` 的页面、UTF-8 页面三种编码都能抽出
    可读正文（不出现成片替换字符）。

## 10. 测试

全部使用 `httpx.MockTransport`，**不在 CI 里打真实网络**。

| 文件（拟新增） | 覆盖 |
|---|---|
| `tests/knowledge/test_crawl_urls.py` | 规范化（大小写、端口、fragment、跟踪参数、参数排序）、相对链接、站外过滤、include/exclude |
| `tests/knowledge/test_crawl_robots.py` | allow/disallow、Crawl-delay 封顶、404/403/5xx 策略、每 origin 只取一次 |
| `tests/knowledge/test_crawl_fetch.py` | 编码识别（UTF-8 / GBK / meta charset）、内容类型过滤、跳转逐跳校验、超时 |
| `tests/knowledge/test_crawl_worker.py` | 深度与页数、去重、unchanged、更新保留文档 ID、失败隔离、取消、索引任务创建、崩溃恢复 |
| `tests/knowledge/test_crawl_api.py` | 422 校验、404 关闭、409 活跃任务/索引关闭、权限、分页、跨租户 |
| `tests/knowledge/test_crawl_security.py` | 私网种子、302 到私网、DNS 解析到私网、出网白名单、错误脱敏 |
| `frontend/e2e/smoke.py`（可选） | 建任务 → 等完成 → 文档列表出现 → 检索命中 |

关键断言：

- 抓取器不为每个页面单独开数据库事务到「抓完才提交」；每页保存后立即可见；
- 同一页面重复抓取不增加 `knowledge_bases.chunk_count`；
- 取消与异常路径不留下 `running` 永久卡住的任务；
- 索引 worker 关闭时不会产生 `pending` 文档。

## 11. 实施计划

### P0（可交付的最小闭环）

1. 模型：`KnowledgeCrawlJob` / `KnowledgeCrawlPage`；`KnowledgeDocument` 加
   `source_url` / `source_kind`；Alembic 迁移。
2. 服务：
   - URL 规范化、链接抽取（`services/knowledge_base/crawl_urls.py`，拟新增）；
   - robots、抓取、编码识别（`services/knowledge_base/crawl_fetch.py`，拟新增）；
   - 任务 CRUD / 认领 / 计数（`services/knowledge_base/crawl_jobs.py`，拟新增）；
   - worker 循环与页面处理（`services/knowledge_base/crawl_worker.py`，拟新增）。
3. API：`api/v1/knowledge/crawl.py`（拟新增）+ DTO。
4. 配置与降级：`core/config.py`、`services/operations/degradations.py`。
5. 启动接线：`main.py` 在 `KNOWLEDGE_CRAWL_ENABLED` 时启动 worker，
   与索引 worker 同级。
6. 前端：抓取弹窗、任务卡片、页面表、取消。
7. 测试：上表 P0 项；跑 `python scripts/check_docs_contract.py`。

### P1

- `web_crawl` Agent 工具：参数 `{knowledge_base_id, urls, max_depth, max_pages}`，
  只创建任务后立即返回 job id；**不进默认放行清单**（有写副作用，需要租户显式
  放行或走审批），工具结果提示模型「用 knowledge_search 等索引完成后再查」；
- 定时增量抓取：复用 cron 调度，按任务配置重跑；用 `source_url + 指纹` 做增量；
- PDF / Office 链接：把字节交给 `parsing.extract_text`，复用 OCR 队列；
- sitemap.xml 发现、原始 HTML 快照、正文可读性抽取、检索结果回链 `source_url`；
- 任务/页面记录保留期清理；Redis 全局 per-host 限速。

### P2

- 浏览器渲染（复用 `browser.*`）以覆盖 SPA；需要独立配额与审批；
- 登录态 / 站点凭据（Secret 注入），只允许运维配置的站点；
- 分布式抓取队列与跨副本协调。

## 12. 不做什么

- **不做通用爬虫平台**：没有自定义解析规则、没有 XPath/CSS 选择器、
  没有插件式 pipeline；
- **不做浏览器**：P0 不执行 JS、不点击、不填表、不登录；SPA 抓不到就失败；
- **不做反爬对抗**：不伪造浏览器指纹、不绕验证码、不轮换代理池；
- **不抓媒体**：图片 / 视频 / 附件不下载，只保存正文文本；
- **不做站点全量镜像**：深度、页数、总字节都有硬上限；
- **不自动删文档**：取消任务、删除任务记录都不删除已保存的知识库文档；
- **不做跨租户共享去重**：不同租户各自保存；
- **不改变 `web_fetch` 的现有行为**：新增参数默认关闭，老路径逐字节不变。

## 13. 风险与取舍

| 风险 | 影响 | 缓解 |
|---|---|---|
| 正文抽取质量差 | 导航/页脚进索引，检索噪声 | P0 接受；P1 接可读性抽取，检索测试对比 |
| SPA / 反爬站点抓不到 | 用户以为功能坏了 | 页面级失败原因明确写「非 HTML / 空正文 / 403」，不做假成功 |
| 存储与索引膨胀 | 磁盘、向量成本 | 页数/字节上限、同 URL 去重、unchanged 跳过、默认关闭 |
| 索引队列被大批页面挤占 | 用户上传的文档排队变慢 | 每租户单任务、页数上限、P1 任务级索引优先级 |
| URL 规范化改变语义 | 极少数站点请求到不同资源 | 只做保守规范化；P1 提供关闭 query 排序的开关 |
| robots 5xx 放行 | 可能不礼貌 | 限速 + UA 标识 + 显式任务；运维可关总开关 |
| 网页提示注入 | 模型把正文当指令 | 内容只作为资料入库；检索结果标来源；不执行网页脚本 |

**为什么不用 `web_fetch` 循环代替？** 那需要模型自己维护待抓队列、去重和
重试，轮次和上下文都会被吃光；而且结果不落库，下次还要重来。抓取任务把
这些状态放到数据库和后台 worker 里，模型只负责决定「抓哪个站」。

**为什么不用外部队列/爬虫服务？** P0 的目标是单机可跑、无新增外部依赖。
现有索引 worker 已经证明「进程内轮询 + 数据库原子认领」够用；需要横向扩展时
再按 §11 P2 引入外部队列，而不是现在就把部署复杂度抬高。
