# 知识库索引任务队列（文件上传慢路径 + OCR 钩子）

> 对标：Octop 知识库的「文档入库 → 索引 → 可检索」异步流程
> 状态：**已实现**
> 目标版本：V0.3（B6 的一半；OCR 引擎选型仍待拍板）

## 1. 要解决什么

上传一个文件进知识库，原来是这样一条**同步长链**：

```
HTTP 请求 → 读文件 → 解析（PDF/Office/OCR）→ 切块 → 向量化 → 写库 → 返回 201
```

问题有三个，而且互相纠缠：

1. **请求会卡住。** 解析一个 5 MB 的扫描 PDF 可能要几十秒，OCR 更久。
   这段时间 HTTP 连接一直挂着，网关先超时，用户看到「上传失败」——
   但文件其实已经收到了。
2. **失败没有痕迹。** 解析失败只能在请求当场抛 4xx。用户改完文件重传，
   之前那次失败**不留任何记录**：没有文档、没有任务、没有错误信息。
   「这份文档到底入库没有」是个没法回答的问题。
3. **扫描件是死路。** PDF 抽不出文本就报错，而报错说「可能是扫描件，
   需要 OCR」——但服务端根本没有 OCR，文档就永久卡在这一步。

还有一个更根本的问题：**「已入库」和「可检索」被当成了一件事**。
文档行建好了不等于内容能搜到，可这两件事在原来的模型里没有区别。

## 2. 根因

慢的那一步（文件解析、OCR）和快的那一步（建行、返回）被绑在同一个请求里，
于是：

- 慢步骤的耗时直接变成接口耗时；
- 慢步骤的失败只能变成一次性的 HTTP 错误，没有可查询的状态；
- 没有「任务」这个概念，就没有排队、重试、续跑。

## 3. 方案

### ① 把「入库」和「可检索」拆开

`knowledge_documents` 增加两个字段：

```
backend/app/models/entities.py:126   KnowledgeDocument.index_status   pending / ready / failed
backend/app/models/entities.py:129   KnowledgeDocument.index_error
```

文档先建（`pending`），索引完成才变 `ready`，失败则 `failed` + 错误信息。
前端的状态列直接读这两个字段。

### ② 任务持久化在库里

新增 `index_jobs` 表（`backend/app/models/entities.py:133`）：

| 字段 | 作用 |
|---|---|
| `status` | pending / running / succeeded / failed |
| `attempts` | 试过几次——连着失败三次和第一次失败不是一回事 |
| `source_path` | 原件的暂存文件名（纯文本导入为空） |
| `error` | 失败原因 |

任务持久化在数据库中。worker 启动时将中断的 `running` 任务恢复为 `pending`，保留尝试次数和暂存原件，再由轮询处理。

### ③ 队列只覆盖慢路径

这是本设计**最重要的取舍**：

| 路径 | 处理方式 | 理由 |
|---|---|---|
| `POST /knowledge-bases/{id}/documents`（纯文本） | **同步**完成，201 即 ready | 内容已经在手里，切块+向量化是本地毫秒级。入队只会让用户多等一轮轮询，没有任何收益。 |
| `POST /knowledge-bases/{id}/documents/upload`（文件） | **排队**，201 即 pending | 解析可能慢、可能失败、可能需要 OCR——这正是队列存在的理由。 |

请求内只做**确定且快**的判断：

- 文件大小超限 → 413，当场；
- 扩展名不支持 → 415，当场
  （`backend/app/services/knowledge_base/parsing.py:128` `ensure_supported_filename`）；
- 其余（文件损坏、扫描件、需要 OCR）→ 交给后台，落进 `index_error`。

扩展名判断放在请求内，是因为它是**确定的、毫秒级**的判断——
让用户等后台失败一次再知道「这个格式不支持」是坏体验。
反过来，「文件是不是损坏的」只有解析才知道，那就该在后台。

### ④ 原件的生命周期

原件必须暂存：OCR 要读的就是这个原件。

```
backend/app/services/knowledge_base/index_jobs.py:90   stage_source    写暂存目录
backend/app/services/knowledge_base/index_jobs.py:107  resolve_source  取回（防路径穿越）
backend/app/services/knowledge_base/index_jobs.py:118  discard_source  删
```

- **默认成功后清理**。设置 `KNOWLEDGE_RETAIN_ORIGINALS=true` 后保留成功索引的上传原件，可通过 `GET /api/v1/knowledge-bases/{base_id}/documents/{document_id}/original` 下载，权限与读取文档一致。重建时可重新解析原件，替换成功后原件与索引一起切换；
- **失败后保留**：用户可能装好 OCR 引擎后重试同一份文件，不该让他重新上传；
- **没人引用的残骸定期清掉**（`index_jobs.py:136` `cleanup_orphan_sources`）：
  进程被杀掉会留下孤儿原件，但**还在队列里等重试的任务，它的原件必须留着**。

暂存文件名是自己生成的（uuid + 扩展名），但它会从数据库回到磁盘路径上，
所以**当成不可信输入处理**：只接受单层文件名，不接受任何分隔符，
并且解析后再校验一次没有越出暂存目录（`index_jobs.py:59` `_safe_stored_name`）。

### ⑤ OCR 是可插拔的钩子，不是硬依赖

```
backend/app/services/knowledge_base/ocr.py:158  get_ocr_provider
backend/app/services/knowledge_base/ocr.py:65   DisabledOcrProvider    默认
backend/app/services/knowledge_base/ocr.py:80   PytesseractOcrProvider 装了才用
```

解析层抽不出文本时抛 `NeedsOcrError`（`parsing.py:31`），
worker 捕获它转去调 OCR 引擎。引擎没配时，报错**要说清楚怎么装**：

> 服务端未配置 OCR 引擎（设置 `KNOWLEDGE_OCR_PROVIDER=pytesseract` 并安装
> pytesseract 与 tesseract 可执行文件后重启）

「配置了但依赖没装」也是同一条路：provider 不可用时**不抛异常**，
而是返回一个会把原因说清楚的 provider——引擎没装是**部署状态**，
不是调用方的错误，不该让整个 worker 崩掉。

### ⑥ 重试不产生重复块

重新索引必须**先删旧块再写新的**（`backend/app/services/knowledge_base/knowledge.py:60`
`replace_document_chunks`）。不先删，同一句话会被召回两次，
知识库的 `chunk_count` 也会越滚越大。

重试是**原地重排**同一个任务（`index_jobs.py:220` `retry_job`），
`attempts` 累加而不是清零——「失败过几次」本身就是信息。
成功后 `error` 会清空（状态是 succeeded，带着一条陈旧的 error 只会让人困惑）。

### ⑦ 接口

| 端点 | 作用 |
|---|---|
| `POST /api/v1/knowledge-bases/{id}/documents/upload` | 201 + `index_status=pending` |
| `GET /api/v1/knowledge-bases/{id}/index-jobs` | 任务列表（状态、错误、尝试次数） |
| `POST /api/v1/knowledge-bases/{id}/documents/{doc_id}/reindex` | 202，重新排队 |
| `GET /api/v1/knowledge-ocr-status` | OCR 引擎状态（前端用来提前告知用户） |

`POST /api/v1/knowledge-bases/{id}/documents`（纯文本）**返回结构不变**，
只是多了 `index_status` / `index_error` 两个字段——前端兼容。

### ⑧ worker 的调度方式

进程内轮询（`index_worker.py:177` `index_worker_loop`），
由 lifespan 启停（`backend/app/main.py:79`），
每个数据库只启用一个索引 worker。多实例部署时，其余实例设 `KNOWLEDGE_INDEX_ENABLED=false`，避免启动恢复重新排队仍在执行的任务。

跨租户：worker 是全局的，所以查任务时显式
`execution_options(include_all_tenants=True)`，处理每个任务前 `set_tenant` 切到该任务的租户
（`index_worker.py:153`）。这一点有专门的测试守着。

## 4. 边界

- **「已入库」不再等于「可检索」。** 这是本功能带来的**行为变更**：
  文件上传返回 201 时内容还没进检索索引。要判断能不能搜，看 `index_status`。
- **纯文本导入保持同步**：它没有慢的那一步，入队只有坏处。
- **文件损坏只能在后台才发现**：请求当场只能判断大小和扩展名。
- **失败信息留在库里，但重试成功后 `error` 会清空**（`attempts` 保留失败次数）。
- **worker 是单进程的**：多实例部署需要外部分布式锁，这里没有。
- **原件目录沿用现有暂存路径**。启用保留时，请在部署中持久挂载该目录。删除文档或成功替换后，失去引用的旧文件由定期清理移除。
- **不保证幂等的跨实例执行**：同一个任务被两个实例同时处理会写两次块
  （`replace_document_chunks` 保证块不重复，但任务状态可能竞争）。

## 5. 配置

| 配置 | 默认 | 作用 |
|---|---|---|
| `KNOWLEDGE_INDEX_ENABLED` | `true` | 关掉则 worker 不启动，上传的文件会一直停在 pending |
| `KNOWLEDGE_INDEX_TICK_SECONDS` | `2.0` | 轮询间隔（秒） |
| `KNOWLEDGE_INDEX_MAX_JOBS_PER_TICK` | `5` | 单轮最多处理多少任务 |
| `KNOWLEDGE_INDEX_STAGING_DIR` | 空（挂在 artifact 目录下） | 原件暂存目录 |
| `KNOWLEDGE_RETAIN_ORIGINALS` | `false` | 保留成功索引的上传原件 |

引用详情和检索测试的片段上下文提供「查看原件」。常见图片在对话框内预览，PDF 使用浏览器查看器打开，其余格式可下载。旧文档如已清理原件，需开启保留后重新上传。

PDF 索引按原始页边界切块，文本页和 OCR 页都保留从 1 开始的物理页码。引用详情显示命中页，查看原件时使用浏览器 PDF 查看器的页码链接。已有 PDF 可用保留的原件重建单文档索引以补充页码。仅有提取文本的文档需要重新上传 PDF。
| `KNOWLEDGE_OCR_PROVIDER` | `disabled` | `disabled` / `pytesseract` |
| `KNOWLEDGE_OCR_LANGUAGES` | `chi_sim+eng` | tesseract 识别语言 |

## 6. 实现位置

| 关注点 | 位置 |
|---|---|
| 任务表 | `backend/app/models/entities.py:133` `IndexJob` |
| 迁移 | `backend/alembic/versions/f3c8d1e5a7b2_add_knowledge_index_jobs.py` |
| 暂存与排队 | `backend/app/services/knowledge_base/index_jobs.py` |
| 执行与轮询 | `backend/app/services/knowledge_base/index_worker.py` |
| OCR provider | `backend/app/services/knowledge_base/ocr.py` |
| 「需要 OCR」信号 | `backend/app/services/knowledge_base/parsing.py:31` `NeedsOcrError` |
| 幂等切块 | `backend/app/services/knowledge_base/knowledge.py:60` `replace_document_chunks` |
| 上传入口 | `backend/app/api/v1/knowledge/knowledge_upload.py:59` |
| 任务接口 | `backend/app/api/v1/knowledge/knowledge.py:281`、`:306`、`:265` |
| worker 启停 | `backend/app/main.py:79` `lifespan` |
| 前端状态列与重试 | `frontend/src/features/knowledge/KnowledgePanel.tsx` |

## 7. 测试

`backend/tests/knowledge/test_knowledge_index_jobs.py`（18 条）：

- 上传后进队列（pending）、worker 跑完变 ready；
- 任务作为库里的行存在，attempts 从 0 开始；
- 纯文本导入仍然同步（无任务）；
- 失败在文档上看得见（`index_status=failed` + `index_error`）；
- 失败能用**同一份原件**重试（换 OCR 引擎后成功）；
- 重试后 attempts ≥ 2；
- 重新索引**不产生重复块**（chunk_count 不变、检索结果不重复）；
- 原件成功后删除、失败后保留；
- 暂存路径穿越被拒绝；
- 任务引用的原件不被「清理孤儿」误删，没引用的会清掉；
- **跨租户的任务也会被 worker 处理**；
- 删文档会连带清掉它的任务（SQLite 不强制外键）；
- OCR 状态接口、未装引擎时的报错带「怎么装」。

## 8. 明确不做

- **不做 OCR 引擎选型**：本功能只提供钩子和 `pytesseract` 一个实现。
  装系统级 tesseract 还是用 pip 方案，是部署方的决定。
- **不做云 OCR**：会让「能离线跑的知识库」变成依赖外部服务的系统。
- **不做导入期下载模型**：同上。
- **不做分布式锁 / 多实例协调**：进程内轮询，单实例。
- **不做优先级队列**：所有任务同等对待，先进先出。
- **不做任务取消**：排队中的任务不能取消。
- **不做病毒扫描**：原件只活到索引完成。
- **不做纯文本导入的入队**：它没有慢的那一步。
