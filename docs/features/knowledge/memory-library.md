# 独立记忆库（prism-memory）：直接搬运 octop-memory

<!-- acceptance: memory-library-browser-review status: implemented_pending_env -->
验收状态：**记忆页浏览器复核未完成**（[验收证据](../../acceptance/evidence/memory-library-browser-review.md)）

<!-- acceptance: postgres-real-regression status: implemented_pending_env -->
验收状态：**真实 PostgreSQL 回归列为后续可选验证**（[验收证据](../../acceptance/evidence/postgres-real-regression.md)）

> 状态：**设计稿**（未开工）
> 对标：[octop-memory](https://github.com/TencentCloud/octop-memory) v1.0.8（TencentCloud，MIT）
> 取代：[long-term-memory.md](long-term-memory.md)（自建的扁平版，保留作历史记录）
> 同构先例：[im-gateway-package.md](../integrations/im-gateway-package.md)（`prism-gateway` 独立包）

## 0. 结论

把 octop-memory 1.0.8 的源码**整包搬进本仓**，成为与 `packages/gateway/` 平级的独立包
`packages/memory/`（发行名 `prism-memory`，导入名 `prism_memory`）。只做两件改造：

1. **改名**：`octop_memory` → `prism_memory`，`octop-memory` → `prism-memory`，
   `octopmemory` → `prismmemory`（Docker/CLI/插件标识随之）；
2. **换宿主接线**：backend 不再自己算记忆，而是调 `MemoryService`。

`OCTOP_MEMORY_*` 环境变量与 `~/.octop*` 默认路径在 M0 **暂不改名**：宿主总是显式传
存储位置与配置，这块留到 M1 单独做（见 §10 的 `PRISM_MEMORY_*` 别名计划）。

不做“按形状重写”，也不做“降级简化”。验收标准是**上游测试断言零改动通过**——
和 gateway 搬迁时那条“31 个用例断言一字未改”同一条标准。

## 1. 问题：现在的实现是自建的扁平版

当前 `记忆` 页面背后是一张 `memories` 表加一个词法打分函数：

| 现状 | 位置 | 能力 |
|---|---|---|
| 单表 `Memory`（content / tags / agent_id / source_conversation_id） | `backend/app/models/entities.py:593` | 一条记忆就是一行文本 |
| 中文二元组 + 英文词、命中比例打分、阈值 0.12 | `backend/app/services/memory_store/memory.py:41` | 词法召回，同义改写召回不到 |
| 每次运行召回 top-5 拼进 system prompt | `backend/app/services/agents/runtime/agent_runtime.py:513` | 只有“注入”，没有“治理” |
| 手工资料 + 词法重合候选 + 暂停/恢复 | `agent.memory_policy` JSON 字段 | 冲突判断靠字符重合，误拦率不可控 |
| 按需提炼（`/conversations/{id}/memories/distill`） | `backend/app/api/v1/knowledge/memory.py:245` | 有接口没入口，前端从未调用 |
| 导入导出 | `backend/app/services/memory_store/memory_portability.py` | 自制 JSON，只能带走“一行文本” |

对比 octop-memory 的分层（L0–L4）：

```text
capture → RawEvent(L0) → extraction → Candidate(L1) → promotion → AtomCard(L2)
              └──event extraction──→ Episode(L2.5)          └────→ Entity/EntityPage(L3) → journal(L4)
```

差距不是“少几个字段”，而是**没有证据链、没有冲突裁决、没有可重建的检索索引**。
这也是为什么它只能做关键词召回：没有 RawEvent 就没有可追溯的原文，没有 AtomCard
就没有“同一事实的新旧版本”，没有 Entity 就没有跨会话聚合。

## 2. 决定：搬运，不是重写

上游是一个干净的六边形架构库，搬运成本远低于重写：

| 事实 | 数值 |
|---|---|
| 许可证 | MIT（`Octop/LICENSE` 同族），允许搬运，需保留版权与许可声明 |
| Python | `>=3.12`（backend 镜像就是 3.12） |
| 核心依赖 | **0**（纯标准库 + SQLite/FTS5；Postgres、向量、LangGraph、MCP 全是 extra） |
| 源码 | `src/octop_memory/` 131 个文件、约 33.6k 行 |
| 测试 | `tests/` 94 个文件、约 24k 行，自带架构边界测试 |
| 公共 API | `Memory`（存储原语）+ `MemoryService`（宿主 API：capture / extract / recall / save / search / get） |

“零核心依赖”这点决定了它是**库**而不是服务：直接 `import`，不需要额外容器、不需要
embedding 服务、不需要向量库。这正是我们之前拿“自托管成本”当理由降级的那部分，
现在证明是不必要的。

### 2.1 搬运边界：库 vs 宿主

必须说清楚，否则验收会落空：**octop-memory 是引擎，不是 Agent 集成层**。上游把
“什么时候捕获一轮对话、召回结果怎么拼进 prompt、模型看到哪些记忆工具、
USER.md/MEMORY.md 怎么做会话快照”放在 **octop-harness** 里。这三件事我们仍然要自己写，
但那是**宿主适配层**（数百行），不是重写记忆算法——Octop 自己也是这么分的。

| 关注点 | 归属 | 我们的落点 |
|---|---|---|
| 捕获过滤、提炼、候选、晋升、页面、召回排序 | prism_memory（搬） | 直接调库 |
| 一轮对话结束触发 capture、prompt 注入、记忆工具 | 宿主 | 复用 `backend/app/services/memory_store/library.py`（M1 已落地），M2 再加捕获 |
| USER.md / MEMORY.md 的文件读写与快照 | 宿主 | 复用现有工作区文件能力 |

## 3. 搬什么：上游能力与模块

整包搬，包括暂时不启用的部分（CLI / bridge / server / dashboard 都是 optional extra，
不装就不生效，但保留下来未来同步成本最低）。

| 模块 | 职责 | 我们用不用 |
|---|---|---|
| `types.py`、`domain/` | 数据结构、UTC、provenance 规则 | ✅ |
| `core.py` | `Memory`：节点树、raw / candidate / atom / entity / episode / journal、后端工厂、可选 LangGraph saver | ✅ |
| `service.py`、`application/runtime.py` | `MemoryService`：capture / extract / recall / save / search / get 编排 | ✅ |
| `application/runtime.py` 的 manual documents | USER.md/MEMORY.md 语义核对、软失效、候选 | ✅（取代 memory_policy） |
| `pipeline/extractor/` | LLM 提炼 + 分批 + 游标（`extracted_ids/v1`） | ✅ |
| `pipeline/promotion/` | 候选 → 原子：晋升 / 合并 / 冲突 / 丢弃 | ✅ |
| `pipeline/recall/` | 主流水线：cache → parse → route → gather → rerank → diversify → suppress → budget → render | ✅ |
| `pipeline/page/`、`pipeline/episode/`、`pipeline/lifecycle/` | 实体页再生成、情景、dreaming/GC | ✅ |
| `storage/backends/sqlite.py` | 13 张业务表 + 5 张 FTS5 + meta，命名空间用表前缀隔离 | ✅ 默认 |
| `storage/backends/postgres.py` | 共享 schema + namespace 键 + GIN 索引 + 连接池 | ✅ 与 DATABASE_URL 同选 |
| `storage/vector/` | Chroma / Qdrant 可选索引 | ⏸ extra，默认关 |
| `operations/migration/portable/` | JSONL / `.hmpkg` 迁移 | ✅ 取代自制导出 |
| `operations/retention.py` | 运行时错误隔离、人工文档对账审计 | ✅ |
| `application/checkpoint_maintenance.py` | LangGraph checkpoint 去重/压缩 | ⏸ 我们没接 LangGraph，先不启用 |
| `adapters/cli`、`adapters/bridge`、`server/`、`adapters/dashboard` | CLI / JSON-RPC / MCP 服务 / 上游自带诊断面板 | ⏸ extra，后续按需 |

### 3.1 数据模型（搬过来就是这些表）

`memory_nodes`（root→branch→leaf 组织树）、`raw_events`、`raw_capture_keys`（捕获幂等）、
`candidates`、`atoms`、`entities`、`aliases`、`entity_pages`、`thread_active_entities`、
`episodes`、`digests`、`journal`，加 5 张 FTS5 虚表（memory / raw / candidates / atoms / episodes）
与一张 `meta`。SQLite 用表名前缀做命名空间，Postgres 用 `namespace` 列。

## 4. 包的硬约束（CI 卡住，不靠自觉）

| 约束 | 检查方式 |
|---|---|
| `prism_memory` 不得导入 `fastapi` / `sqlalchemy` / `app.*` / `prisma.*` | 包内 `tests/test_prism_boundary.py`（AST 扫全部源码）+ 上游 `test_architecture_boundaries.py` |
| 核心安装不引入任何第三方依赖 | `importlib.metadata.requires("prism-memory")` 里只剩 `extra == ...` 的条件依赖 |
| 包不读宿主配置、不建连接 | 连接、DSN、LLM 全部由宿主构造后注入 |
| 包不做鉴权 / 租户 / 审计 | 这些留在 backend，命名空间由宿主决定 |
| `py.typed` + `mypy --strict` | 与上游一致，CI 跑 `mypy` |
| 保留 MIT 头 | 每个搬运文件的版权头不改；仓库根加 `packages/memory/NOTICE` |

## 5. 目录

```text
packages/memory/                 # 与 packages/gateway/ 平级的独立包
  pyproject.toml                 # name = "prism-memory"，src layout，hatchling（沿用上游）
  uv.lock                        # 与上游一致的锁定结果，CI 用 --locked
  README.md / README_CN.md       # 上游文档 + 顶部“搬运副本”横幅
  NOTICE                         # 上游项目、版本、tag、commit、MIT 声明、改动范围
  UPSTREAM.md                    # 同步策略、改名表、实测基线
  Makefile                       # 上游的 format / lint / typecheck / test
  src/prism_memory/              # 上游 131 个文件原样搬运（仅改 import 与包名）
  tests/                         # 上游 94 个测试文件 + test_prism_boundary.py
  docs/                          # 上游 docs/agent/*（PROJECT_MAP / DECISIONS / KNOWN_RISKS）
  plugins/                       # openclaw / hermes / harness 适配器（上游测试会读）
  scripts/                       # 上游脚本 + vendor_upstream.py（本仓新增）
  assets/                        # README 引用的图，缺了文档契约测试会红
  evals/ examples/               # 上游示例与检索评估
```

为什么连 `.github/` 和 `plugins/` 都搬：上游 `tests/test_agent_docs.py` 会把
`AGENTS.md`、`CONTRIBUTING.md`、`docs/agent/*`、`.github/ISSUE_TEMPLATE/*`、
`plugins/*/README.md` 全部当作“公共文档契约”来校验存在性与链接。少搬一个目录，
测试就红——这本身就是“整包搬运”的证据。唯一没搬的是 `.cursor/`、`.codebuddy/`、
`.githooks/`（本地工具配置，与库行为无关）。

## 6. 宿主接线（backend）

### 6.1 存储与命名空间

| 维度 | 方案 |
|---|---|
| SQLite（默认，与 `DATABASE_URL=sqlite:///…` 一致） | 每租户一个文件 `DATA_DIR/memory/tenant-{tenant_id}.sqlite`；文件内按命名空间分表 |
| PostgreSQL | 复用同一个 DSN，`octop_memory` 同构 schema + namespace 前缀（上游已实现，直接用） |
| 命名空间（对应现在的“范围”） | `tenant:{tenant_id}` = 租户级（所有 Agent 可见）；`agent:{agent_id}` = Agent 专属 |
| 召回 | 两次召回（租户 + 当前 Agent）后合并，按 `atom_id` 去重；保持“别的 Agent 的记忆不注入” |

选“两次召回”而不是“给 atom 加 owner 列”，是因为命名空间是上游的一等概念，
改 owner 语义会动到晋升与实体聚合；两次召回只在宿主层做合并，库不用改。

### 6.2 召回注入

替换 `agent_runtime.py` 里现有的 `retrieve_block()`：

```python
block = memory_service.recall_for_prompt(
    query=user_input,
    namespace=f"agent:{agent.id}",
    max_results=settings.memory_inject_limit,   # 默认 5，沿用现有配置
)
# block.snippets / block.rendered；只注入经治理的 AtomCard，不回灌聊天原文
```

失败仍降级为“没有记忆”，与现在一致。原有的 `[User-maintained memory takes precedence]`
由库的手工文档优先级取代：命中人工文档时，冲突的自动原子被抑制（`manual_documents/recall/v1`）。

### 6.3 捕获与提炼

| 时机 | 调用 |
|---|---|
| 一轮对话结束（`agent_runtime` 的收尾） | `service.capture_turn(...)`：按角色/长度/脱敏策略过滤后落 RawEvent，幂等键 `raw_capture_keys` |
| 后台 worker（新增，可关） | `service.extract(...)`：LLM 提炼候选 → 晋升 → 页面再生成；游标持久化，失败不推进 |
| 手工保存 | `service.save(kind=...)`，kind 取 `Fact` / `Preference` / `Decision` / `Task`：不调 LLM，直接生成 RawEvent + Candidate + AtomCard |

**不再“每轮多一次模型调用”**：提炼是异步后台任务，按游标增量跑，和上游一致；
对话本身只做捕获（纯 SQLite 写入，微秒级）。

### 6.4 LLM 适配

库只认 `LLMClient` 协议（`call_llm(prompt, ...) -> str`）。M2 会在
`backend/app/services/memory_store/` 下加一个 LLM 适配模块，把调用转给现有 AI 网关：

- 复用 `Gateway`（选路、重试、熔断、token 配额、用量记账）；
- 模型取 Agent 配置的模型，可单独覆盖 `MEMORY_EXTRACT_MODEL`；
- 网关失败抛 `LLMClientError`，库侧按 `failure_reason` 降级（不硬失败）。

这样记忆提炼也进用量报表，不会成为一条绕过配额的暗路。

### 6.5 强记忆：从 JSON 字段改成真正的文件

现状是 `agent.memory_policy` 里两段文本 + 词法碰撞。搬运后：

| 旧 | 新 |
|---|---|
| `policy.profile` | Agent 工作区的 `USER.md` |
| `policy.instructions` | Agent 工作区的 `MEMORY.md` |
| 词法重合 ≥ 0.12 → 待审 | `reconcile_manual_documents()`：LLM 判定“同一主体/范围、互斥、有原文引用”才软失效旧原子并生成替换候选 |
| `suppressed_ids` / `reviewed_ids` | `manual_documents/v1` + `manual_documents/recall/v1` 抑制清单 |
| 保存后立即生效 | 保存落文件 + 后台对账，下一次构造上下文生效（语义一致，实现更准） |

界面上“强记忆与审阅”改成两个文件编辑框 + 对账状态（complete / partial / uncertain /
unavailable / stale / too_large，直接沿用上游状态机），候选列表显示来源原话。

### 6.6 管理 API

`/api/v1/memories*` 全部改由库的 `application/dashboard_data.py` 支撑。旧接口保形：

| 旧接口 | 新实现 |
|---|---|
| `GET /memories?q=` | `Memory.search()` / `list_atoms()`（FTS5，不是 `contains`） |
| `POST /memories` | `Memory.store()`（写入手工证据） |
| `DELETE /memories/{id}` | `Memory.deprecate_atom()`（软失效 + journal，不物理删） |
| `POST /conversations/{id}/memories/distill` | `service.extract()`（终于有前端入口） |
| `GET/POST /agents/{id}/memories/export`、`.../import` | `operations/migration/portable/`（JSONL / hmpkg） |
| `GET/PUT /agents/{id}/memory-policy` | 改文件 + `reconcile_manual_documents()` |

新增只读接口（前端要用）：`/memories/atoms`、`/candidates`、`/episodes`、`/journal`、
`/raw-events`、`/entities`、`/stats`、`/storage`。

### 6.7 `/memory` 斜杠命令

`backend/app/services/conversations/slash.py:191` 的处理器改成调
`service.search(corpus="atom")`，输出带路径与时间的结构化列表；顺带补上
`/memory save <文本>`（模型可见工具之外的人工入口）。

## 7. 数据迁移（旧 `memories` 表 → 新库）

一次性脚本 `backend/scripts/migrate_memories.py`，可重跑：按「正文 + 标签」判重，
规则与 portable 导入一致；迁移崩在半路留下的孤儿 atom（记忆库里有、主库没标注）
会被就地补标注回收，不会写出第二份同样的记忆。

| 旧字段 | 新落点 |
|---|---|
| `content` | `AtomCard.assertion` + `verbatim_quote`（原文即引用） |
| `agent_id` | 命名空间 `agent:{id}`；为空则 `tenant:{tenant_id}` |
| `tags` | 话题分支（`root → branch`）的节点名；无标签落 `未分类` |
| `source_conversation_id` | 合成一条 `RawEvent`，`payload` 记会话 id，保留 provenance |
| `created_at` | `occurred_at` / `created_at`（UTC） |
| `memory_policy.profile` / `instructions` | 写入 `USER.md` / `MEMORY.md`（若文件已存在则追加分隔段） |
| `memory_policy.suppressed_ids` | 迁移期按 id 映射写入抑制清单；映射不到的丢弃并记日志 |

迁移脚本产出 `迁移报告.json`（条数、跳过、失败 id）。Alembic 里只做**删表**，不做双写：
旧表在迁移确认后同一版本删除，代码里不留 fallback（同 gateway 的“不留双实现”原则）。

## 8. 删除清单（同一个 PR 内删干净）

| 删除 | 原因 |
|---|---|
| `backend/app/services/memory_store/memory.py` | 被 `prism_memory` 取代 |
| `backend/app/services/memory_store/memory_portability.py` | 被 `operations/migration/portable` 取代 |
| `backend/app/models/entities.py` 的 `Memory` 模型 | 表已删 |
| `backend/app/api/v1/knowledge/memory.py` 的 CRUD 实现 | 改薄为调用库 |
| `frontend/src/features/memory/MemoryPolicy.tsx` 的词法候选逻辑 | 改调后端对账状态 |
| `docs/features/knowledge/long-term-memory.md` 的“明确不做” | 已被本文件取代，保留为历史 |

## 9. 前端

记忆页面按上游信息架构重建，不再是一张表：

| 区块 | 内容 |
|---|---|
| 概览 | 原子/实体/情景/候选数量、最近提炼状态、增长曲线 |
| 原子 | 断言、主体、置信度、重要度、来源原话、时间；可编辑（生成后继并失效旧原子） |
| 候选 | 待审列表，支持晋升 / 合并 / 冲突 / 丢弃，显示证据引用 |
| 情景 / 日志 | Episode 时间线；journal 记录决策与人工修改 |
| 原始事件 | 只读证据，支持按会话过滤（默认脱敏） |
| 强记忆 | USER.md / MEMORY.md 编辑器 + 对账状态 + 待审冲突 |
| 存储 / 迁移 | 库大小、备份、按 Agent 导出导入、JSONL / hmpkg |

前端只调后端 HTTP，不直连 SQLite（上游自带的 dashboard 是诊断工具，不搬进产品）。

## 10. 配置（宿主侧，包不读环境变量）

| 变量 | 默认 | 说明 |
|---|---|---|
| `MEMORY_BACKEND` | `sqlite` | `sqlite` / `postgres`，默认跟随 `DATABASE_URL` |
| `MEMORY_DIR` | `DATA_DIR/memory` | SQLite 落盘目录 |
| `MEMORY_INJECT_LIMIT` | `5` | 每次注入条数（沿用现有 `MEMORY_INJECT_LIMIT`） |
| `MEMORY_CAPTURE_ENABLED` | `true` | 是否捕获对话 |
| `MEMORY_EXTRACT_ENABLED` | `false` | 后台提炼；默认关，灰度再开 |
| `MEMORY_EXTRACT_MODEL` | 空 | 空则用 Agent 模型 |
| `MEMORY_EXTRACT_INTERVAL_SECONDS` | `300` | 后台 worker 周期 |
| `MEMORY_RECALL_MIN_COVERAGE` | `0.0` | 上游 `min_token_coverage` 默认值，先不收紧 |
| `MEMORY_VECTOR_BACKEND` | 空 | `chroma` / `qdrant`，需要装 extra |

## 11. 验收

| 期 | 验收（可执行） |
|---|---|
| **M0** 搬运 | `cd packages/memory && mypy --strict src && ruff check src tests && pytest` 与上游同版本 CI 结果一致（同 pass / skip 数）；`pip show prism-memory` 的 Requires 为空；边界测试通过 |
| **M1** 读路径 | `pytest backend/tests/knowledge/test_memory.py`（改写后）覆盖：保存→召回→注入、命名空间隔离、租户+Agent 合并去重、失败降级；旧 `memories` 数据迁移后召回结果与迁移前人工对照一致 |
| **M2** 捕获提炼 | 一轮对话产生 RawEvent；重复捕获幂等；提炼失败不推进游标；候选晋升生成 AtomCard + journal；用量报表出现提炼调用 |
| **M3** 强记忆 | USER.md 冲突事实软失效旧原子并生成替换候选；不确定时不失效；对账状态机六种状态可展示 |
| **M4** 迁移与运维 | 导出→另一租户导入→条数与断言一致；备份/恢复覆盖记忆库；删表后旧代码无残留引用（`grep` 为零） |

M0 的核心验收是“**上游测试断言零改动**”。一旦要改断言，就说明这是重写而不是搬运，
必须在本文里写清楚改了什么、为什么。

### M0 实测（本地，Python 3.12.13 / Windows / 无 PostgreSQL）

| 项 | 结果 |
|---|---|
| 源码与测试 | 131 个源文件（33,621 行）、95 个测试文件（24,069 行），与上游 v1.0.8 逐文件一致（除改名） |
| ruff | `check` 与 `format --check` 均通过（225 个文件） |
| mypy | strict 通过（131 个源文件，零 issue） |
| pytest | **1510 passed / 289 skipped / 4 failed**；skip 全是未配 `TEST_POSTGRES_DSN` 的 PG 用例 |
| 包边界 | `tests/test_prism_boundary.py` 2 条：禁止 `app/backend/gateway` 导入；裸 import 不拉起 fastapi/sqlalchemy |
| 4 个失败 | 均为上游测试里的 POSIX/Windows 平台假设，未改断言；其中 3 条在未改名的上游检出上同样失败。逐条原因见 `packages/memory/UPSTREAM.md` |

一个环境注意点：这台机器在仓库目录下运行时写用户 `%TEMP%` 会被拒绝，pytest 的
`basetemp` 会回落到仓库内，SQLite 随后报 `unable to open database file`。
跑包内测试时把 `TMPDIR/TEMP/TMP` 指到 `packages/memory/.tmp/` 并加 `--basetemp=.tmp/pytest`。
这不是包的问题，CI（Linux）不需要这一步。

### M1 实测（backend 读路径已切到独立库）

实现与初稿的出入，都是落地时才看清的：

| 初稿 | 实现 | 为什么 |
|---|---|---|
| 密级 / 标签 / 来源会话存在 AtomCard 上 | 新增宿主表 `memory_annotations`（主键 = atom_id，带 tenant_id / agent_id / tags / sensitivity / source_conversation_id） | 库的 AtomCard 只有事实与证据，没有产品字段；改库结构就破坏了「搬运」。宿主标注表是治理层，符合上游「产品语义留在宿主」的分工 |
| 注入调 `search_atoms` 或 `recall_for_prompt` | 注入调 `MemoryService.recall`（prompt 召回） | `search_atoms` 只吃关键词：整句「我们用的主题是什么？」直接 0 命中；`recall` 会做查询解析与打分。列表页的关键词过滤仍用 `search_atoms` |
| 命名空间 `tenant:{id}` | `t_<租户hex>` / `t_<租户hex>_a_<agenthex>` | 命名空间会被拼进表名，UUID 的 `-` 不是合法标识符，必须去掉 |
| 旧表在同一 PR 删除 | 旧 `memories` 表保留到迁移脚本 `--drop-old` 执行；应用代码已不再读写它（只有迁移脚本读） | 删表前必须先跑数据迁移；部署顺序是「先迁移、后删表」，不能靠 Alembic 抢跑 |

改动的消费方（全部改成走 `LibraryStore`，不再碰 `memories` 表）：

| 位置 | 以前 | 现在 |
|---|---|---|
| `agent_runtime` 注入 | 自建词法打分 | `LibraryStore.recall` → `MemoryService.recall`，合并 Agent + 租户两个命名空间并去重 |
| `/api/v1/memories*` | SQLAlchemy 直查 | `LibraryStore.list / save / get / delete` |
| `/memory` 斜杠命令 | 直查 `memories` | `LibraryStore.list` |
| 工作区搜索的记忆命中 | `content.icontains` | 库的 FTS5 |
| 备份导出/导入 | 表导表 | 库的 `list` / `save`（带密级与标签） |
| 会话提炼 | 写 `Memory` 行 | `LibraryStore.save(level=会话级别)` |
| 强记忆候选 | 词法打分 `memories` 行 | 词法打分库里的 atom（判定规则不变，仍是宿主语义） |

验收结果（backend 本地）：

```text
tests/knowledge/test_memory.py .................. 17 passed
test_memory_portability / memory_review_eval / workspace_search / search_api /
slash / backup ................................ 72 passed, 2 skipped
```

测试隔离补了一条：记忆库落在 SQLite 旁边的 `memory/` 目录，不在业务表里，
所以 `tests/conftest.py` 的 `clean_tables` 需要额外删掉这个目录——否则同一个
session 级临时目录会让用例互相看到对方的记忆。

数据迁移：`python -m scripts.migrate_memories --dry-run` 先看条数，`--apply` 写入，
`--drop-old` 删旧表。判重按「正文 + 标签」，所以**旧表与标注表互不干扰**：
标注表里已有的其它记忆（正常 API 写入的）不会阻塞迁移，只有正文重复才算重复。
单条被治理规则拦下时跳过并记账、保留旧表（不删），处理完重跑即可；
`--force` 会跳过判重强制写入，会写出重复记忆，只在明确知道后果时用。

### M2 实测（捕获 + 后台提炼已接线，默认关）

| 文件 | 职责 |
|---|---|
| `backend/app/services/memory_store/library.py` | 新增 `capture_turn()`：一轮对话写成 L0 证据，失败只记日志 |
| `backend/app/services/memory_store/llm.py` | `GatewayLLMClient`：把库的 `call_llm` 接到 AI 网关（配额 / 熔断 / 用量记账），`asyncio.run` 包住异步 provider |
| `backend/app/services/memory_store/extract_worker.py` | 有界队列（200）+ 单 daemon worker；满了就丢并记日志，`drain()` 给测试用 |
| `agent_runtime._finalize` | 回复落库、commit 之后触发捕获；`memory_extract_enabled` 为真时入队提炼 |

默认全关，两个开关分开：

| 变量 | 默认 | 说明 |
|---|---|---|
| `MEMORY_CAPTURE_ENABLED` | `false` | 写入 L0 证据。开之前要先确认脱敏与保留策略——捕获的是用户原文 |
| `MEMORY_EXTRACT_ENABLED` | `false` | 后台提炼。开之前要确认用哪个模型与预算 |
| `MEMORY_EXTRACT_MODEL` | 空 | 空则用 Agent 自己的模型 |

三个键同时进了**运行时配置**白名单（`memory_capture_enabled` / `memory_extract_enabled` /
`memory_extract_model`），租户管理员可以在「运行时配置」页热改，不必改环境变量重启。
读取顺序照旧：环境变量 > 租户覆盖 > 默认值；关掉 `RUNTIME_SETTINGS_ENABLED` 时
逐字节等价于直接读 `Settings`。

降级语义（都有用例）：

- 捕获抛异常 → 只记 `warning`，回复照常返回；
- 提炼失败（模型不可用 / 返回非 JSON）→ 库返回 `failure_reason`，不抛到请求；
- 队列满 → 丢弃该会话并记日志，绝不阻塞回复；
- 提炼调用走网关，产生用量记录，不是绕过配额的暗路。

验收：`tests/knowledge/test_memory_capture.py` 4 条（捕获落证据、默认不落、提炼降级、
入队并排空）+ `tests/knowledge/` 全目录通过。

候选页（M2 UI）已接上：

| 位置 | 内容 |
|---|---|
| `GET /api/v1/memories/candidates?agent_id=&status=` | 列出候选（默认 pending），带断言、来源原话、置信度、重要度、主体 |
| `POST /api/v1/memories/candidates/{id}/promote` | 走库的 5 项检查晋升；重复/冲突由库裁决，不在这里重写规则 |
| `POST /api/v1/memories/candidates/{id}/reject` | 标记 `rejected`（软拒绝，证据仍在） |
| `frontend/src/features/memory/MemoryReview.tsx` | 选 Agent → 待审候选列表 → 晋升 / 丢弃；裁决后刷新记忆列表 |

「从会话提炼」也已接上：聊天页标题栏新增「提炼记忆」按钮，调
`POST /api/v1/conversations/{id}/memories/distill`，成功后就地显示「已提炼 N 条」，
失败显示「提炼失败」；按钮在运行中或无用户消息时禁用。

仍然没做：**合并 / 冲突的人工面板**（库会返回 `merged` 与 `conflict`，但前端只有
「晋升 / 丢弃」两个动作）。

### M3 实测（手工资料的语义对账）

| 位置 | 内容 |
|---|---|
| `backend/app/api/v1/knowledge/memory_documents.py` | `GET /agents/{id}/memory-policy/review-status`（只读、不调模型）；`POST .../reconcile`（显式对账，走网关） |
| `MemoryPolicy` 前端 | 显示对账状态（complete / partial / uncertain / unavailable / failed / stale / disabled / too_large / not_checked），加「语义对账」按钮 |
| 文档内容 | 仍存在 `agent.memory_policy.profile` / `.instructions`，由宿主映射成 `USER.md` / `MEMORY.md` 传给库——不引入工作区文件依赖 |

对账的判定在库里：同一主体/范围、互斥、有原文引用才软失效旧原子并生成替换候选；
`uncertain` 时原记忆不动。失败会变成 502 而不是 500。

### 统一待审列表（A 方案）

之前记忆页有两个「待审」：强记忆词法命中的原子、以及提炼/对账产生的候选，动作还不同。
现在合成一个列表：

| 类型 | 来源 | 动作 | 影响 |
|---|---|---|---|
| `candidate` | L1 候选（pending / conflict / needs_review） | 晋升 / 丢弃 | 改事实 |
| `recall` | 已是原子、但与人工资料冲突 | 保留召回 / 暂停召回 | 改注入，不改事实 |

接口 `GET /agents/{id}/memory-review` 一次返回两类（同一条断言已有候选时不再重复列召回项），
每条带 `actions` 告诉前端显示哪组按钮。前端在同一个「待审」卡片里分组渲染：
「事实候选」在上，「召回冲突」在下。`MemoryPolicy` 只保留文档编辑、对账状态与已审记录。

### M4 实测（第一批：统计与存储占用）

| 位置 | 内容 |
|---|---|
| `backend/app/api/v1/knowledge/memory_stats.py` | `GET /memories/stats?agent_id=`（原子 / 待审候选 / 证据 / 情景）；`GET /memories/storage`（后端类型、路径、字节数） |
| `LibraryStore.stats / storage` | 按命名空间汇总；SQLite 读文件大小，PG 只报类型 |
| 记忆页工具栏 | 「共 N 条」旁边显示「原子 / 待审 / 证据」实时计数 |

验收：`tests/knowledge/test_memory_stats.py` 4 条（空态、写入后计数、按 Agent 过滤、
存储路径与字节数）。

### M4 第二批（.hmpkg 整包 + 库快照）

定了格式分工：**人可见的迁移走逻辑格式，恢复走库快照**。

| 通道 | 格式 | 覆盖 | 跨后端 |
|---|---|---|---|
| `GET/POST /agents/{id}/memories/export`、`import` | 自家 JSON | 原子 + 标签 + 密级 | ✅ |
| `GET/POST /agents/{id}/memories/package` | `.hmpkg`（zip，L0–L4） | 证据、候选、原子、实体页、情景、journal | ❌ 仅 SQLite |
| `backend/scripts/memory_snapshot.py` | SQLite 在线备份 | 整个租户的库，字节级 | ❌ 仅 SQLite |

`.hmpkg` 直接调库的 `pack` / `adopt`（`operations/migration/portable`），
不是我们另造一层；导入默认 `on_conflict=skip`，坏包返回 422 而不是 500。
快照用 SQLite 在线备份 API，可以在服务运行时备份；**恢复要停服务**，脚本会打印警告。

验收：`tests/knowledge/test_memory_package.py` 3 条（导出→导入到另一个 Agent→原子数增加、
非 zip 包 422、导出审计）；快照脚本本地冒烟：seed → backup → restore 成功。

**存储维护**（第三批）：`backend/scripts/memory_maintenance.py`

| 命令 | 行为 |
|---|---|
| `report --tenant X [--agent Y]` | 按命名空间统计各层行数、文件字节数、页数与 freelist |
| `vacuum --tenant X` | 先在线备份 `<db>.before-vacuum.<时间>.bak`，再 `VACUUM`，报压缩前后字节 |

验收：`tests/knowledge/test_memory_maintenance.py` 2 条（体检计数、VACUUM 后数据不变且生成备份）。

**PostgreSQL 分支**：`report` / `vacuum` 按后端分派。

- PG 的库是「共享 schema + `namespace` 列」，所以计数按 `WHERE namespace = %s`，表名不带前缀；
- `VACUUM (ANALYZE)` 在 autocommit 下跑（PG 不允许在事务里 VACUUM）；不做备份，它不破坏数据；
- schema 名不写死，从 `information_schema` 查 `memory_nodes` 所在 schema。

本地没有 PG，单测用 `skipif(DATABASE_URL 不是 postgresql)` 跳过；数据结构断言留给有 PG 的 CI。

**去重压缩**：已接上游 `prism_memory.pipeline.lifecycle.consolidate.run_consolidation`，
对同一实体内高相似（Jaccard 阈值）的原子做合并，较差者标记为 superseded；不调用模型。
入口：`POST /api/v1/memories/consolidate`（默认 `dry_run=true`）、
`python -m scripts.memory_maintenance consolidate --tenant X`（默认 dry-run，`--apply` 才写入）。
上游的 slim 仍只用于 LangGraph checkpoint，不用于原子表。

**仍未做**：PG 下的 `.hmpkg` 与快照（PG 用 pg_dump；接口仍然明确返回 422，不假装支持）。

### M5 实测（模型可见的记忆工具）

自动注入解决「记过的能进上下文」，但模型不能主动查、也不能主动记。补两个内建工具：

| 工具 | 参数 | 行为 |
|---|---|---|
| `memory_search` | `query`、`limit`（1–20） | 走库的 FTS，返回 id / 正文 / 标签；只读 |
| `memory_save` | `content`（≤1000）、`tags`（≤10） | 写入当前 Agent 命名空间；写 `memory.tool.save` 审计 |

实现要点：

- 注册：启动时按租户播种（`ensure_builtin_capabilities` → `ensure_memory_tools`），
  网关再按需兜底注册一次，和 `artifact.read` 同一套路；管理员停用后不会被重建。
- 执行：走网关分支（需要 db + agent_id），不是匿名内置函数；因此继承策略、审计、超时。
- 策略：两个工具都进 `DEFAULT_ALLOWED_TOOLS`。理由是**作用域被锁死**——只读写当前
  Agent 的命名空间 + 租户共享，不碰文件系统与网络；写操作有审计。若某租户要收紧，
  显式 deny 规则仍然优先生效。

验收：`tests/knowledge/test_memory_tools.py` 3 条——模型用 `CALL:memory_save` 真的落一条
记忆并产生审计；`memory_search` 能召回刚写的断言；工具列表把两个工具标成
`default_allowed`。

**可见性**：`GET /tools` 的 `ToolRead` 增加派生字段 `default_allowed`（由策略表决定，
不落库）。工具页在名字后面显示「平台内建 · 默认放行」，管理员不用猜为什么这些工具
没写规则也能用；要收紧仍然是在策略页写显式 deny。

### 记忆详情（证据链可见）

列表只给断言，但「可追溯」是独立记忆库相对扁平表的唯一硬优势，所以必须让人点得开：

| 层 | 内容 |
|---|---|
| L2 原子 | 断言、置信度、重要度、数据级别、时间 |
| L0 证据 | 来源原话 + 命中的原始事件（事件类型、时间、正文） |
| 标注 | 归属 Agent / 租户、标签、来源会话 |

接口 `GET /memories/{id}/detail`；前端点「详情」开抽屉。人工写入或旧数据没有证据时
显示「没有可追溯的原始事件」，不假装有。

验收：`tests/knowledge/test_memory.py` 新增 3 条（详情带证据、缺失 404、分页 limit/offset）。

**分页**：列表默认每页 20，前端「第 x / y 页」+ 上一页/下一页；后端沿用 `limit`/`offset`
与 `total`。之前只取前 50 条且无法翻页，记忆多了以后等于看不到。

### M5 实测（MCP：多终端共享记忆）

`POST /api/v1/mcp/memory`：无状态 JSON-RPC over HTTP，复用现有 Bearer 鉴权，
和 `agents/mcp_gateway.py` 同一形态（拒绝带 `Origin` 的请求，防浏览器 DNS rebinding）。

| 方法 | 结果 |
|---|---|
| `initialize` | 协议版本协商（2024-11-05 / 2025-03-26 / 2025-06-18 / 2025-11-25） |
| `tools/list` | `memory_search` / `memory_get` / `memory_save` |
| `tools/call` | 读工具要 `read`，`memory_save` 要 `write:agents`；只读凭据写会返回 `isError` |
| 无 `id` 的通知 | 202（按 MCP 规范不回响应） |

作用域是**租户级命名空间**（不是某个 Agent 的私有空间），所以多个终端看到同一份记忆。
`memory_get` 返回正文 + 来源原话 + 证据，和记忆页的详情抽屉同源。

客户端配置（Claude Code / Cursor 的 Streamable HTTP MCP）：

```json
{"mcpServers": {"memory": {"url": "http://127.0.0.1:8011/api/v1/mcp/memory",
  "headers": {"Authorization": "Bearer <API_KEY>"}}}}
```

验收：`tests/knowledge/test_memory_mcp.py` 7 条（握手、工具清单、写读闭环、只读拒绝、Origin 拒绝、
未知方法、通知 202）。

记忆页底部有「MCP 接入（多终端共享）」卡片：按当前站点推导地址、给出完整 `mcpServers`
JSON、一键复制，并管理**终端令牌**。

令牌与 API Key 分开：

| 维度 | API Key | 记忆令牌（`mmt_`） |
|---|---|---|
| 身份 | 某个用户 / 角色 | 某个终端 |
| 权限 | 角色全量 | 只读（`read`）或读写（`read` + `write:agents`） |
| 生效范围 | 全 API | 实际上只用于 MCP（权限已收窄） |
| 吊销 | 删 Key | `DELETE /memories/tokens/{id}`，立即 401 |

明文只在创建时返回一次，库里存 SHA-256；`/memories/tokens` 只回前缀。

### M5 实测（可选向量索引）

`MEMORY_VECTOR_ENABLED=true` 时，`open_memory` 会给上游 `Memory` 注入向量索引与 Embedding 适配器：
- 索引落在记忆库目录的 `tenant-<token>-vectors.sqlite`（按 `namespace` 隔离），不新增外部向量库依赖；
- Embedding 复用知识库配置（本地哈希 / ONNX / 远程），维度不一致时自动降级为词法召回并记录告警；
- 写入时同步 upsert，召回走上游 `recall_for_prompt` 的 vector 分支；删除原子时同步删除向量；
- 开启后可执行 `python -m scripts.memory_maintenance backfill-vectors --tenant X [--agent Y]` 回填历史原子；
- 默认关闭，关闭时行为与 FTS 路径逐字节不变。

验收：`tests/knowledge/test_memory_vector.py`（向量索引写入/检索/删除、命名空间隔离、开关关闭、
去重压缩 dry-run/apply 与 API）。

### 情景与日志（L2.5 / L4 可见）

记忆页新增「情景与日志」卡片（选 Agent）：

| 层 | 接口 | 内容 |
|---|---|---|
| L2.5 情景 | `GET /memories/episodes?agent_id=` | 摘要、情绪、强度、时间；只读，只在提炼开启后产生 |
| L4 日志 | `GET /memories/journal?agent_id=` | 晋升 / 废弃 / 修正的追加式记录，含 actor 与备注 |

日志是「这条记忆怎么来的」的最终依据：原子被替换、候选被丢弃都会留一条，删除原子
也会留下 `deprecate`（用例就是这么断言的）。前端只读展示，不提供编辑。

验收：`tests/knowledge/test_memory_stats.py` 新增 1 条（情景空态 + 删除后日志有记录）。

## 12. 分期

| 期 | 范围 | 依赖 |
|---|---|---|
| **M0** | 搬运 + 改名 + 包边界 + CI | 无 |
| **M1** | backend 读路径（recall / save / list / search）+ 旧数据迁移 | M0 |
| **M2** | capture + extract worker + 候选/晋升 API + 前端候选页 | M1 |
| **M3** | USER.md / MEMORY.md + 对账 + 前端强记忆页 | M1（可与 M2 并行） |
| **M4** | 迁移（JSONL / hmpkg）、统计、存储维护、备份接线 | M2/M3 |
| **M5** | 可选向量索引、独立 MCP 服务（`[server]` extra）、去重压缩 | M4，按需求 |

平台也可以单独启动记忆 MCP HTTP 进程。在 `backend/` 下运行
`python -m uvicorn app.memory_mcp_server:app --host 127.0.0.1 --port 8012`。
客户端继续使用 `/api/v1/mcp/memory` 和平台签发的令牌。先由平台完成数据库迁移，
再启动 MCP 进程。每个副本须启用 `AUTH_ENABLED`，并使用同一控制面数据库和记忆后端。
跨主机部署使用共享 PostgreSQL，避免各副本分别读写本地 SQLite。令牌查询与吊销复用
平台控制面数据库。这个进程只提供记忆 MCP 接口，令牌仍在平台管理。
终端的搜索和按 ID 读取只查租户共享命名空间。管理页选中 Agent 时只列该 Agent 的专属记忆，
运行时召回仍同时使用该 Agent 的专属记忆与租户共享记忆。

## 13. 风险

1. **上游演进速度快**（1.0.x 迭代密集）。缓解：`packages/memory/UPSTREAM.md` 记录 tag + commit，
   本地改动只允许“改名”一类；每次同步跑改名脚本 + 上游测试，冲突时以上游为准。
2. **测试依赖比运行时重**。上游 94 个测试需要 `langgraph`、`mcp`、`fastapi`、`psycopg`
   等 dev 依赖；CI 要多装一组 dev extra，构建时间上升。缓解：把 checkpoint/CLI/server
   相关测试标 extra，核心套件用零依赖跑。
3. **两套存储并存期的备份语义**。记忆库从 PostgreSQL 表变成“SQLite 文件或 PG 独立 schema”，
   现有 `backup` 服务按表导出会漏。缓解：M4 把记忆库纳入备份清单，迁移脚本产出报告。
4. **捕获把敏感内容写进证据库**。上游默认 `redact_secrets=true`、`store_raw_content=true`，
   与我们的密级（`sensitivity`）模型还没有对齐。缓解：M1 只开“手工保存”，
   M2 捕获默认关，先把脱敏与保留策略定下来再开。
5. **Postgres 路径默认没人跑**。缓解：CI 起一个 PG 服务跑 `test_backend_parity.py`，
   不通就红。
6. **许可与归属**。MIT 允许搬运，但必须在 `NOTICE` 与文件头保留版权；对外文档注明
   来源与版本，不能只写“自研”。

## 14. 不做什么

1. **不做“上游能力裁剪版”**：不删模块、不改算法参数、不把 FTS5 换成 `LIKE`。
   用不到的能力靠 extra 不安装，而不是删代码。
2. **不接 LangGraph checkpoint**：我们的运行时不是 LangGraph，`checkpoint_maintenance`
   与 saver 相关代码保持未启用，等真需要再说。
3. **不搬上游 dashboard**：它是诊断工具，产品前端按 §9 自己做。
4. **不做双写 / 灰度开关**：旧表迁移后删除，不回退。
5. **不把记忆做成独立服务**（M5 之前）：L1 进程内形态足够，独立进程只在需要
   多终端共享（MCP）时再上。
6. **不承诺“语义检索默认开启”**：向量是可选 extra，默认仍是 FTS5 + 排序去重，
   开了向量也要跑同一套 recall 流水线。

## 15. 交付验证状态

功能面（M0–M5）已完成并通过本地回归；下面是**尚未在真实环境验证**的四项。
按当前决定，本项目以宿主机本地运行为标准路径，**Docker 验证暂缓、不作为阻断项**。

| 项 | 状态 | 备注 |
|---|---|---|
| Docker 构建 | 暂缓 | `backend/Dockerfile` 已 `COPY packages/memory /packages/memory`，`requirements.txt` 已 `-e ../packages/memory`；镜像未构建过 |
| PostgreSQL | 已验证 | CI 的 `postgres` job 在真实 PG 上跑 PG 分支用例（迁移 + 列级漂移 + JSON 往返）；本地另用 PostgreSQL 18 实例复现过 `alembic upgrade head` 与 `tests/platform/test_postgres_dialect.py`。`.hmpkg` / 快照在 PG 下明确拒绝（已测） |
| 浏览器复核 | 未做 | 待审、情景与日志、详情抽屉、MCP 令牌管理只过了 `tsc` + vitest |
| 迁移演练 | 已验证 | 真库副本上跑通：43 条旧记忆（含空白/长文/L2/L3/租户级等边界）→ 写入 42 条、跳过 1 条空白；**重跑写入 0 条**；中途崩溃留下 12 个孤儿 atom，重跑全部回收，最终 78 条标注 / 44 个 atom，无重复。旧表按 `--drop-old` 删除后数据完好 |

启用容器前的第一件事仍是 `docker compose build backend`：确认镜像里能装上
`prism-memory` 并启动。写在这里，避免以后有人以为“文档写了就是验证过了”。
