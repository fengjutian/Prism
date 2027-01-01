# Roadmap

## 本地运行与模型供应商管理

项目以宿主机直接运行作为开发和日常使用的标准路径。安装、启动、迁移和验证流程均以无需 Docker 为验收条件。下文的 Docker Sandbox 条目记录既有实现。依赖容器执行器的功能须单独明确本地支持范围，保留现有的隔离要求。

- [x] 完善本地启动：以 `scripts/dev.ps1` 和 `scripts/dev.sh` 为入口，说明前后端和数据库的安装、初始化、启动与升级步骤，并在无 Docker 环境验证。
- [x] 在「组织 → 模型目录」提供本地供应商管理：平台超管可新增、编辑、启停和测试连接，预置 MiniMax、DeepSeek 配置入口。
- [x] 将供应商地址和模型 ID 持久化在本地后端。密钥加密保存，页面只显示配置状态。
- [x] Agent 模型选择器与网关使用同一份已启用模型清单。连接测试按指定供应商执行。现有环境变量路由继续服务已有模型。
- [x] 在页面设置新 Agent 的默认模型：组织 → 模型目录顶部输入框 +「保存默认模型」，
  `GET /api/v1/models/default`（读 `read`，写平台超管），存本地目录库的 `catalog_settings`，
  未设置时回落 `MODEL_NAME`；新建 Agent（含模板、人设两条路径）与编辑页预填都读它，
  见 [features/models/model-discovery.md](features/models/model-discovery.md)
- [ ] 验收：全新本地环境无需 Docker 即可启动，在界面配置两家供应商、测试连接、为 Agent 选择模型，并验证重启后配置保留。
  <!-- acceptance: local-first-boot status: implemented_pending_env -->
  验收状态：**全新本地环境无需 Docker 即可启动**（[验收证据](acceptance/evidence/local-first-boot.md)）

## 前端组件迁移：移除 Ant Design

目标是移除前端对 Ant Design 的直接依赖。采用 shadcn/ui 的源码自持方式，在
`frontend/packages/ui/src/` 管理可复用组件和样式。弹窗、菜单、选择器等交互使用
Base UI 原语，视觉沿用项目主题变量、20px 页面内边距和 Lucide 图标。对话输入继续使用
Chatscope，JSON 编辑继续使用 Monaco。

- [x] 试点：迁移知识库列表与新建弹窗，建立本地 Table、Button、Input 和 Dialog。
- [x] 长期记忆：迁移列表、新增和 Agent 记忆迁移弹窗。
- [x] 补齐共享组件：表格加载与空状态、表单反馈、选择器、菜单、标签页、抽屉和确认弹窗。
  新代码禁止新增 `antd` 或 `@ant-design/*` 导入。
- [x] 分批迁移：先完成知识库详情，再迁移工作区导航、登录和设置，最后迁移各管理页。
  表格页逐一核对现有筛选、分页、排序和行操作，表单页核对校验与权限行为。
- [x] 清理依赖：删除 Ant Design Provider、React 兼容补丁、旧图标导入和失效的
  `.ant-*` 样式，卸载直接依赖并更新锁文件。
- [ ] 验收：源码无 `antd` 或 `@ant-design/*` 导入，依赖清单无相关直接依赖，
  前端构建与测试通过。浏览器复核浅色、深色和窄屏，检查弹窗焦点归还、键盘导航和权限可见性。
  <!-- acceptance: antd-removal-acceptance status: implemented_pending_env -->
  验收状态：**浏览器复核浅色、深色和窄屏**（[验收证据](acceptance/evidence/antd-removal-acceptance.md)）

> 静态部分已核过：源码零 `antd` / `@ant-design/*` 导入，`package.json` 与锁文件均无直接依赖，
> `.ant-*` 样式为 0，`tsc -b` / `vite build` / `vitest run` 全绿（10 个文件 54 个用例）。
> 剩下的是浏览器人工复核那一步（浅色 / 深色 / 窄屏、焦点归还、键盘导航、权限可见性），
> 由 CI 的 Browser smoke 独立会话跑，不要在本地抢桌面。

## V0.1 Agent Core
- ✅ Agent CRUD、Conversation、消息持久化
- ✅ Model Provider 抽象
- ✅ Mock / OpenAI-compatible Provider
- ✅ React 管理和聊天界面
- ✅ 文档解析（txt/md/csv/html/pdf/**docx/xlsx**，docx/xlsx 走 python-docx / openpyxl，见
  [features/knowledge/office-knowledge-import.md](features/knowledge/office-knowledge-import.md)）
- ✅ 知识库索引队列（文件上传排队索引、任务持久化续跑、失败可见可重试、OCR 钩子，见
  [features/knowledge/knowledge-index-queue.md](features/knowledge/knowledge-index-queue.md)）
- ✅ 知识库 OCR 引擎（扫描版 PDF / 图片识别；本地 **rapidocr + pymupdf** 纯 wheel 方案，
  模型随包落地不联网下载，逐页回退 + 页数上限 + 超时，见
  [features/knowledge/knowledge-base.md](features/knowledge/knowledge-base.md)）
- ✅ 聊天附件（上传解析成文本 → 注入上下文 → 落在会话历史里，见
  [features/conversations/chat-attachments.md](features/conversations/chat-attachments.md)）
- ✅ 工作区搜索（跨 Agent/会话/消息/记忆/知识库文档/产物元数据，子串匹配非语义，见
  [features/knowledge/workspace-search.md](features/knowledge/workspace-search.md)）
- ✅ 用量报表 xlsx 导出（openpyxl 单表时间序列，口径与屏幕一致，见
  [features/operations/usage-xlsx-export.md](features/operations/usage-xlsx-export.md)）
- ✅ 审计视图（哈希链校验 + 前缀筛选 + 分页；Agent 增删改也写审计，见
  [features/governance/audit-view.md](features/governance/audit-view.md)）
- ✅ SSE、测试与统一错误契约

## V0.2 Harness
- ✅ Tool Registry、JSON Schema 校验、Policy Engine（deny-by-default）
- ✅ Tool Call Loop（轮次上限可运行时配置，默认 24）、审计事件与工具调用记录
- ✅ Context Compaction（按字符预算丢弃最旧历史）
- ✅ 上下文占用分解（分项占用视图 + 工具结果/工具定义单独计量 + 超预算标记，见
  [features/conversations/context-breakdown.md](features/conversations/context-breakdown.md)）
- ✅ 上下文超预算裁剪（工具循环请求前裁回预算内，工具调用与结果成对处理，见
  [features/conversations/context-trim.md](features/conversations/context-trim.md)）
- ✅ Run / RunEvent 持久化 + 事件流查询
- ✅ 限流与每日运行配额
- ✅ SSE 流式输出
- ✅ Evaluation（JSON 数据集 + 断言 + CLI，可进 CI）
- ✅ MCP（stdio 客户端 + 同步 + 仍走治理链）
- ✅ Skill System（指令包 + 运行时注入 + 预算截断）

## V0.3 Execution
- ✅ Rust Executor + Docker Sandbox（隔离参数、超时取消、CPU/内存/PID 限制、
  stdout/stderr 截断、workspace 生命周期）
- ✅ `execution_type=executor` 打通治理链（注册校验 → Schema → Policy → Audit → Docker）
- ✅ 产物收集、SHA-256 校验、索引与下载接口、租户级产物列表与前端「产物」视图
- ✅ 输入文件挂载（只读挂载本租户产物，见
  [features/execution/executor-input-mounts.md](features/execution/executor-input-mounts.md)）
- ✅ 网络白名单（平台级白名单 + 工具挑一个 + `host` 永禁，见
  [features/execution/executor-network.md](features/execution/executor-network.md)）
- ✅ 执行中流式日志（容器输出边跑边进事件流，见
  [features/execution/executor-streaming-logs.md](features/execution/executor-streaming-logs.md)）
- ✅ Sandbox backend trait（trait + docker/gVisor 后端已落地，见
  `rust-executor/src/sandbox.rs`；**Firecracker microVM 后端已实现**，
  走 vsock 控制通道，需要 Linux + KVM；端到端未在真实 KVM 上验证，见
  [features/execution/executor-firecracker.md](features/execution/executor-firecracker.md)）
  <!-- acceptance: firecracker-microvm status: implemented_pending_env -->
  验收状态：**端到端未在真实 KVM 上验证**（[验收证据](acceptance/evidence/firecracker-microvm.md)）
- ✅ 工具结果大 payload 旁路（结果剥离 + `artifact.read` 取回，见
  [features/tools/tool-result-offload.md](features/tools/tool-result-offload.md)）

## V0.4 Enterprise
- ✅ OIDC、组织与多租户、RBAC、**ABAC 资源级授权**
  （已落地：API Key + OIDC/JWT 认证、三角色 RBAC、数据层多租户隔离、
  租户生命周期与成员关系、资源归属/标签与 ABAC 规则，见
  [features/governance/abac.md](features/governance/abac.md)；**平台超管视图已落地**，见
  [features/operations/cost-accounting.md](features/operations/cost-accounting.md)）
- ✅ SQLite 为主数据库：默认部署使用 SQLite，新功能优先验证 SQLite 上的数据迁移与回归，CI 以 SQLite 为主。
- PostgreSQL / MySQL 保留语法与迁移兼容（离线渲染校验进 CI），真实 PostgreSQL 回归列为后续可选验证，
  MySQL 真实实例回归由 `TEST_MYSQL_DSN` 驱动。
  <!-- acceptance: postgres-real-regression status: implemented_pending_env -->
  验收状态：**真实 PostgreSQL 回归列为后续可选验证**（[验收证据](acceptance/evidence/postgres-real-regression.md)）
- ✅ Redis 已支持作为可选限流后端。
- ✅ 持久化工作流：进程内后端（每步提交、幂等续跑）已落地；Temporal 适配层已写，
  待真实 Temporal 服务验证，见 [features/workflows/durable-workflows.md](features/workflows/durable-workflows.md)
  <!-- acceptance: durable-workflows-temporal status: implemented_pending_env -->
  验收状态：**待真实 Temporal 服务验证**（[验收证据](acceptance/evidence/durable-workflows-temporal.md)）
- ✅ 审计、限流、配额、成本管理（限流与配额已落地，审计已做哈希链防篡改 +
  **外部锚定**（文件 / HTTP，能检出尾部删除，见
  [features/governance/audit-anchoring.md](features/governance/audit-anchoring.md)）；
  **按工具调用次数配额**已落地，见
  [features/governance/tool-call-quota.md](features/governance/tool-call-quota.md)；
  用量报表与 xlsx 导出已落地，**金额口径也已落地**：价格表 + 运行级 `RunCost`
  快照 + 覆盖率，见 [features/operations/cost-accounting.md](features/operations/cost-accounting.md)）
- OpenTelemetry（已落地：链路、3 个指标、日志 trace 关联；默认关闭）

## V1.0 Platform
- ✅ Workflow 编排（[features/workflows/workflow-dsl.md](features/workflows/workflow-dsl.md)）：
  六类节点、节点级 checkpoint 与续跑、条件出边、循环、审批挂起、mermaid 只读图 + 管理视图
- ✅ **工作流拖拽画布**（React Flow，与 JSON 编辑器同一份 spec；节点坐标存在
  `position` 字段里，不进执行语义，见 [features/workflows/workflow-dsl.md](features/workflows/workflow-dsl.md) §6.2）
- ✅ Agent Studio（单 Agent 工作台：配置 / 真实运行预览 / 版本发布同页，见
  [features/agents/agent-studio.md](features/agents/agent-studio.md)）
- ✅ Agent 版本与回滚（[features/agents/agent-versions.md](features/agents/agent-versions.md)）、
  **发布 / 灰度**（[features/agents/agent-releases.md](features/agents/agent-releases.md)）、
  **Secret 管理**（[features/governance/secrets.md](features/governance/secrets.md)）
  —— 三项均含管理界面
- ✅ 多 Agent 协作（团队 / 任务分发，见
  [features/agents/team-collaboration.md](features/agents/team-collaboration.md)）
- ✅ SDK / CLI（零依赖 Python SDK + `agent-platform` 命令，见
  [features/integrations/sdk-cli.md](features/integrations/sdk-cli.md)）；Webhook（平台无关层，见
  [features/integrations/webhook-channel.md](features/integrations/webhook-channel.md)）已实现；**私有化部署待做**
- ✅ **AI 网关**：多上游路由（逻辑模型 id → 上游）、请求韧性（重试 / 熔断 / fallback）、
  事前 token 配额（预留 → 结算），见 [features/models/ai-gateway.md](features/models/ai-gateway.md)。
  上游配置为空时行为与改造前一致，现有部署零改动
- ✅ **插件生态**：插件市场（本地目录 + 平台超管安装/上传）+ 前端 UI 渲染宿主
  （白名单渲染器），见 [features/tools/plugin-protocol.md](features/tools/plugin-protocol.md)
- ✅ **技能包与 SkillHub**：整包资源安装/卸载 + 本地目录市场，见
  [features/tools/skill-packages.md](features/tools/skill-packages.md)
- ✅ **内置成品技能**：随代码发布的内置技能 + 内置执行器工具 + Office 能力镜像
  （Word/Excel/PowerPoint 生成与页面预览；配 `EXECUTOR_OFFICE_IMAGE` 才启用，默认不开），见
  [features/tools/office-documents-skill.md](features/tools/office-documents-skill.md)
- ✅ **平台化面**：管理员后台（平台超管跨租户控制台）+ 偏好设置（服务端持久化）+
  **MCP 服务器管理 / 市场**（本地目录市场 + 平台超管安装 + 子进程环境隔离）+
  **存储后端抽象**（`StorageBackend` 协议 + 本地实现，行为与抽象化前逐字节不变）+
  **二进制读取守卫 + 图片工作区中间件**（字节入口守卫 + 产物图片回灌视觉模型），见
  [features/governance/admin-console.md](features/governance/admin-console.md)、
  [features/client/preferences.md](features/client/preferences.md)、
  [features/tools/mcp-servers.md](features/tools/mcp-servers.md)、
  [features/operations/storage-backends.md](features/operations/storage-backends.md)、
  [features/execution/binary-guard.md](features/execution/binary-guard.md)
- ✅ **Agent 模板目录**：293 个内置角色定义（agency-agents 271 个 + 从 Octop 搬来的 22 个默认专家，均 MIT）+ 目录浏览 +
  按模板一键创建 Agent，见 [features/agents/agent-templates.md](features/agents/agent-templates.md)

## V1.1 / V1.2 已立项（部分已实现）

以下能力此前列为「明确不做」，现按产品决定转为「要做」。目标、设计取舍与验收口径
统一写在 [features/planning/planned-backlog.md](features/planning/planned-backlog.md)。

- **V1.1**
  - ✅ 审批超时自动拒绝（待审批 TTL + 后台回收，见
    [features/workflows/hitl.md](features/workflows/hitl.md) §3.5）
  - ✅ 多级审批（串行审批链，全部通过才执行，见
    [features/workflows/hitl.md](features/workflows/hitl.md) §3.5）
  - 专家头像（PNG/JPEG/WebP，存储后端 + 无头像回退 emoji）
    —— ✅ 已实现，见 [features/agents/agent-avatars.md](features/agents/agent-avatars.md)
  - 表达式能力增强 + 沙箱脚本节点（进程内保持可判定；图灵完备的脚本关进隔离执行器）
    —— ✅ 已实现，见 [features/workflows/workflow-expressions-and-script.md](features/workflows/workflow-expressions-and-script.md)
- **V1.2**
  - 专家市场发布（打包 / 签名 / 安装 / 升级 / 卸载，包内无可执行代码）
    —— ✅ 已实现，升级保留资源 ID，遇到租户修改时拒绝覆盖，见
    [features/agents/expert-market.md](features/agents/expert-market.md)
  - 通用流程引擎（HTTP / script / form / delay / subflow 节点，保留确定性重放）
    —— ✅ 已实现，见 [features/workflows/workflow-general-nodes.md](features/workflows/workflow-general-nodes.md)
  - 跨租户 impersonation（限时、只读/读写、全程审计、UI 横幅）
    —— ✅ 已实现，见 [features/governance/impersonation.md](features/governance/impersonation.md)
  - 语义缓存（无工具/无检索、低温度、同租户同 Agent、高相似阈值）
    —— ✅ 已实现，见 [features/models/semantic-cache.md](features/models/semantic-cache.md)
  - Prompt 防火墙 / 内容审核（block / redact / log，可插拔分类器）
    —— ✅ 已实现（规则引擎 + 模型 rail；第三方 HTTP 分类器未接），见 [features/governance/guardrails.md](features/governance/guardrails.md)

统一约束：默认关闭、先审计后生效、租户隔离不例外、迁移可回滚。
完成一项时更新 [features/planning/planned-backlog.md](features/planning/planned-backlog.md) 的状态与
对应功能文档的「明确不做」段落。

## 独立记忆库（prism-memory）

把 octop-memory 1.0.8（MIT）整包搬进本仓，成为与 `packages/gateway/` 平级的独立包，取代现有的
单表 + 词法召回实现。设计、迁移与验收见 [features/knowledge/memory-library.md](features/knowledge/memory-library.md)。

- [x] M0 搬运：`packages/memory/src/prism_memory` 源码 + 测试 + 改名 + 包边界；上游测试断言零改动通过
      （本地实测 1510 passed / 289 skipped / 4 个 Windows 平台断言失败，见 `packages/memory/UPSTREAM.md`）。
- [x] M1 读路径：backend 召回/保存/检索改调 `MemoryService`；旧 `memories` 表数据迁移后删除
      （迁移脚本 `backend/scripts/migrate_memories.py`；旧表待 `--drop-old`）。
- [x] M2 捕获与提炼：对话结束落 RawEvent，后台 worker 增量提炼，候选晋升 + journal
      （`MEMORY_CAPTURE_ENABLED` / `MEMORY_EXTRACT_ENABLED` 默认关；候选审阅页与「提炼记忆」按钮已接）。
- [x] M3 强记忆：USER.md / MEMORY.md + LLM 对账，取代 `memory_policy` 的词法候选
      （对账与状态已接；待审已合成一个列表：事实候选用晋升/丢弃，召回冲突用保留/暂停召回）。
- [x] M4 迁移与运维：统计 / 存储占用、`.hmpkg` 整包迁移、SQLite 快照、体检/VACUUM（含 PG 分支）
      （PG 的整包与快照未接；去重压缩见 M5）。
- [x] 模型可见的记忆工具：`memory_search` / `memory_save`（默认放行、写操作审计）。
- [x] MCP 记忆服务：`POST /api/v1/mcp/memory`（JSON-RPC，Bearer 鉴权，租户级共享）。
- [x] MCP 终端令牌：`mmt_` 前缀，只读/读写、可单独吊销（`/memories/tokens`）。
- [x] M5 可选：向量索引（`MEMORY_VECTOR_ENABLED`，SQLite 持久化 + 复用知识库 Embedding）；MCP 独立进程形态（`python -m uvicorn app.memory_mcp_server:app`）；去重压缩（`consolidate` / `POST /memories/consolidate`）。

### 交付验证（按决定暂缓 Docker）

项目以**宿主机本地运行**为标准路径（见本文开头）。Docker 验证不作为当前阻断项，
只登记为待办；其余三项在真实环境跑过一次才算交付完成。

- [ ] **Docker 构建**（暂缓）：`backend/Dockerfile` 已加 `COPY packages/memory /packages/memory`、
      `backend/requirements.txt` 已加 `-e ../packages/memory`，但镜像未实际构建过；一旦启用容器，
      先验证 `docker compose build backend` 能装上 `prism-memory` 并启动。
      <!-- acceptance: container-image-build status: deferred -->
      验收状态：**镜像未实际构建过**（[验收证据](acceptance/evidence/container-image-build.md)）
- [x] **PostgreSQL 路径**：CI 的 `postgres` job 在真实 PG 上跑通 PG 分支用例（迁移 + 列级漂移 +
      JSON 往返）；本地另用 PostgreSQL 18 实例复现过 `alembic upgrade head` 与
      `tests/platform/test_postgres_dialect.py`（5 条全过）、`test_memory_maintenance.py -k pg`。
      `.hmpkg` 与快照在 PG 下明确拒绝（已测）。
- [ ] **浏览器复核**：记忆页的待审列表、情景与日志、详情抽屉、MCP 令牌管理只过了
      `tsc` 与 vitest，没有人工点过。
  <!-- acceptance: memory-library-browser-review status: implemented_pending_env -->
  验收状态：**记忆页浏览器复核未完成**（[验收证据](acceptance/evidence/memory-library-browser-review.md)）
- [x] **迁移演练**：拿真库副本（先备份）跑 `python -m scripts.migrate_memories --apply --drop-old`：
      43 条旧记忆（真实标注元数据 + 真实消息正文，另加空白 / 长文 / L2 / L3 / 租户级等边界）
      → 写入 42 条、跳过 1 条空白；**重跑写入 0 条**（不写重复）；中途崩溃留下 12 个孤儿 atom，
      重跑全部回收，最终 78 条标注 / 44 个 atom，无重复。演练同时暴露并修掉三个真问题：
      ①标注表非空就整体拒绝迁移（真库当时正好有 36 条正常 API 写入的标注，脚本根本跑不起来）；
      ②`--force` 重跑把同一批记忆写出第二遍；③崩溃留下「库里有、主库无标注」的孤儿 atom。
      回归用例见 `backend/tests/knowledge/test_migrate_memories.py`（9 条）。

## 工程质量

### 验收口径机读化

文档用「✅ 已实现」覆盖了「代码写完 + 单测绿」，于是一件事在 roadmap、feature 文档、
功能索引里会同时呈现三种互斥状态，而机器没有任何办法发现——证据链的薄弱点早就不在
「有没有做」，而在「凭什么说做完了」。

现在验收口径是**机器可读的**：

- `docs/acceptance/spec.json` 是唯一来源：每条能力登记状态、涉及文档、未完成的验收项、
  证据文件位置。
- 每份登记文档带一行机器标记 `<!-- acceptance: <id> status: <status> -->`，并原样包含
  清单里的状态文案；任一处与清单不符 → 门禁红。
- 状态与证据强绑定：写 `implemented` 就不许还有待验收项；证据文件里每条待办要写清
  状态/原因/前置，标「已验证」的还必须有验证日期——口头验收不许过。
- 能力落地后，文档里旧的否定句（「本版不做语义缓存」之类）由清单钉住，删了不许再回来。

门禁：`python scripts/check_acceptance.py`（本地 `check_all.py --fast` 与 CI 各有一道），
单测见 `scripts/test_acceptance.py`，机制说明见 [acceptance/README.md](acceptance/README.md)。

### CI 门禁重新变得可信

`ci` workflow 从 2026-12-02 到 2026-12-30 连续失败 **400 次**。根因不是某条门禁坏了，
而是**门禁自己短路**：第一个失败的步骤让后面所有步骤变成 skipped，于是 `Test` 一步
都没跑过——仓库看起来"全红"，却没有任何一条具体的失败信息。

拆开短路后暴露出的 33 条真实失败已逐条修掉（quality-gates 安装路径、backend job 缺
`SECRETS_KEY`、缺 Playwright 浏览器、rust-executor userns、`.gitignore` 吞掉插件 UI
产物、PG 迁移 boolean→int、word/document 契约等）。此后 `ci` 与 `Runtime reliability`
两个 workflow **连续两轮全绿**（`f72ca25d`、`d0bc3c81`）。

配套三道保险：

- [x] **门禁各报各的**：CI 里每个步骤独立结算，一个失败不再屏蔽其余步骤；本地
      `scripts/check_all.py` 同样是「跑完全部门禁再汇总」，不会让一道门禁藏住别的问题。
- [x] **分支保护**：`main` 要求 19 个 required status check 全绿才允许合并；
      `strict=false`、`enforce_admins=false`（保留直推 main 的工作流），禁止 force push
      与删除分支。
- [x] **提交前本地门禁**：`AGENTS.md` 早就写了「提交前必跑 `check_all.py --fast`」，
      但那只是一行文字，没有任何东西会被它拦住——写下来的约定不是门禁。新增
      `.githooks/pre-commit`（每个 clone 跑一次 `git config core.hooksPath .githooks`
      启用），门禁红就以退出码 1 拦下提交；`SKIP_CHECK_ALL=1` 是唯一的逃生阀，必须
      显式使用。hook 是 sh 脚本但没有 `.sh` 后缀，`.gitattributes` 因此单列
      `.githooks/** text eol=lf`，否则在 `core.autocrlf=true` 的 Windows 上检出就是
      CRLF，`#!/bin/sh` 直接跑不起来。

### 类型检查棘轮（mypy）

主后端此前没有任何类型检查关卡：`packages/gateway/` 和 `packages/memory/` 两个独立包都跑 `mypy`，
反而是 8 万多行、400 多个端点的主应用裸奔。直接上「必须 0 错误」不现实——
2026-12-11 首次实测（非严格模式 + `ignore_missing_imports`）有 **487 条存量错误、散在 127 个文件**，
主要是 `responses=` 的 arg-type（285 条）与 `attr-defined`（38 条）。
主应用已清零，`app` 基线同步收紧至 **0 条**。
`tests/` 另有一条基线，起步 **84 条 / 39 个文件**，当前同样是 **0 条**（两条基线都已清零）。

所以用棘轮而不是一刀切：

- 基线 `scripts/mypy-ratchet-baseline.json` **按文件**记条数（只记总数的话，
  「修好 A 3 条、写坏 B 3 条」总数不变，等于没守）；任何文件多一条即 CI 失败。
- 校验入口 `scripts/mypy_ratchet.py`，已进 CI 的 backend job（`Type check (mypy ratchet)`）。
- 新增代码必须类型干净；存量逐步还。**变少时**跑 `--write` 收紧基线。
- 基线随 mypy 版本和平台变化：`backend/pyproject.toml` 里把 `platform` 钉成 `linux`
  （Windows 上默认会算成 477 条，与 CI 的 Linux 对不上），
  升级 `requirements/dev.txt` 里的 mypy 时必须重新生成，并在 commit message 里写清条数变化。

- [x] 基线 + 棘轮 + CI 关卡（2026-12-11）
- [x] 第一轮还债：487 → 213（`_ERRORS` 字面量统一标 `ResponsesSpec`，消灭 285 条
      `responses=` 的 arg-type；顺带修掉 `ErrorCode.PERMISSION_DENIED` 这个不存在的错误码，
      详见「错误码」一节）
- [x] 第二轮还债：213 → 158（`LibraryStore.list` 改名 `list_memories`，解开方法名遮蔽
      `builtins.list` 导致的 8 条伪错误；`rowcount` 收敛到 `app/db/result.affected_rows`，
      消灭 14 条；Windows ctypes 的 18 条按模块/行就地收窄；`attr-defined` 清零）
- [x] 第三轮还债：158 → 131（`**kwargs` 展开的那一类改用 TypedDict / `dict[str, Any]`
      收口：`_usage_fields` → `UsageFields`、cookie 属性、`root_entries`；熔断器的
      `tuple[object, ...]` 换成带字段名的 `_CircuitSignature`，顺带把「按魔法下标取配置」
      改成按名字取；`is_eval_agent_name` 的 `bool(x) and x.f()` 改成 `x is not None and ...`，
      让 mypy 真正完成收窄）
- [x] 第四轮还债：131 → 118（`SendMessageResponse` 加 `from_orm_messages()` 工厂，路由不再把
      ORM 行塞进 `MessageRead` 字段；`McpTransportConfig` 协议改成只读属性，`McpServerSpec`
      这个冻结 dataclass 才满足协议）
- [x] 第五轮还债：118 → 115（审计锚定发现链头 `seq` / `entry_hash` 为空时**拒绝锚定**，
      不再拿 None 算出一个「合法但错误」的哈希，配了回归测试；出口代理的 CIDR 判断把
      「网络为空」的规则显式挡在比较之外）
- [x] 第六轮还债：115 → 92（`types-PyYAML` 进 dev 依赖，3 条 `import-untyped` 消失；
      `@computed_field` 叠 `@property` 的 3 处按 pydantic 官方建议就地 ignore；
      新增 `as_read()` 把 17 处 `Page[X](items=<ORM>)` 的 items 显式转成 DTO）
- [x] 第七轮还债：92 → 81（`ConnectorService.list` 同样遮蔽内建 `list`，改名
      `list_instances`；`scopes`、`_previews`、`diagnostics` 三处容器补标注；
      `me_read()` 去掉 `MeRead` 根本没声明的三个字段——pydantic 默认 `extra=ignore`，
      这三个字段一直被静默丢弃）
- [x] 第八轮还债：81 → 75（把「命中上限」存成 `hit_limit: int | None` 而不是
      bool + 让类型检查猜不变量；`dsl` 解析后显式断言 `ast.Expression`；
      给 `conversation_history` / `run_finalization` / `skill_import` 三处补上真的判空。
      **顺带修掉第二个真 bug**：`impersonation.create_grant` 里 `(user_agent or None)[:300]`
      在请求不带 User-Agent 时是 `None[:300]` → TypeError → 500，已加回归测试并用
      「先还原成旧代码确认测试会红」的方式验证过）
- [x] 第九轮还债：75 → 68（`Row` 不是 `tuple`：`dict(rows.all())` 与 `_resolve(rows)` 都改成
      显式取列/转元组；`sections` 的页码允许 `None`；`sb.scalars().all()` 返回 `Sequence`，
      按声明转回 `list`；`as_read` 的 TypeVar 绑到 `BaseModel`，`type[T]` 才有 `model_validate`；
      Pillow 的 `metadata` 落成普通 `dict[str, Any]`）
- [x] 第十轮还债：68 → 57（`BuiltinImplementation` 改成 `Callable[..., dict]`——调度器对本地目录工具
      会追加 `grant_key`，原签名谎称「只有一个参数」；`_QUEUE` 补上 `| None` 的哨兵类型；
      工作流表达式的 `ast.Dict` 显式拒绝 `{**x}` 并逐项收窄；Anthropic provider 两处
      「先 `get` 再 `isinstance`」的双重求值改成先落变量）
- [x] 第十一轮还债：57 → 56（`abac._record_deny_and_raise` 标成 `NoReturn`。它写审计后必抛 403，
      但签名写的是 `-> None`，于是 `enforce()` 的 `-> AbacDecision` 在类型上「可能走完不返回」。
      这是**授权路径**，签名说谎比数字难看更值得修）
- [x] 56 → 0：显式验证 API DTO、收窄可空值和异步回调类型，并修正 Bridge 代理查询参数转发。
- [x] `tests/` 纳入棘轮（`--scope tests`，基线 `mypy-ratchet-baseline-tests.json`，
      起步 84 条 / 39 个文件）。单独一条基线而不是并进 app：否则「产品代码越来越干净」
      这个数字会把「测试代码一直没人管」盖住
- [x] `tests/` 的 28 条降到 0：原先主要集中在夹具与 `client` 返回值的类型（`TestClient`
      的 `response.json()` 是 `Any`，大量断言依赖它），已补类型标注

### 测试覆盖率

2026-12-12 实测（`pytest --cov=app`，439 个文件）：**87.7%（32,152/36,679 行）**。
数字本身不差，问题是**没有门槛**——删测试、或者新加一大块不带测试的代码，CI 都不会说话。
所以把门槛设成 **85%**（留出平台差异与依赖 skip 的余量），写进 CI 的 `Test` 步骤。

口径说明：`[tool.coverage.report]` 排除了 `if TYPE_CHECKING:`、`...`、`raise NotImplementedError`
这几类不可能被执行的行，所以分母比 2026-12-12 之前的读数（37,753）小。

覆盖率最低的几个域（语句数 ≥ 150）：

| 域 | 覆盖率 |
|---|---|
| `services/browser` | 75%（572/767） |
| `services/crawler` | 72.1%（165/229） |
| `services/skills_catalog` | 73.7%（640/868） |
| **`services/bridge`** | **98%（923/939）** ← 从 68.7% 补上来 |
| `api/v1/integrations` | 79.5%（794/999） |
| `workflows` | 79.5%（1216/1530） |

覆盖率最低的几个文件都在 `services/browser`：`layout.py` 10% / `observation.py` 23% /
`stability.py` 17% / `page_audit.py` 21%——它们的代码由
`Runtime.callFunctionOn` 送到浏览器里执行，Python 侧只负责把字符串拼出来，本进程永远
不会 import，属于**统计口径的盲区**，不是没人测。

- [x] 覆盖率实测 + 85% 门槛进 CI
- [x] 补 `services/bridge` 的 manager 层测试（`manager.py` 34.7% → 82.6%，整整一层从「基本没测」
      到「主路径都覆盖」）。新文件 `tests/integrations/test_bridge_manager.py` 覆盖：启停、
      `client_for` 的 503、请求/流式委派、`stop_all` 的「不写 disconnected」、restore 只挑
      connected 的出站连接、以及重连守护的「断开 → 退避 → 重连 → 标记连上」全链路
- [x] 修掉 4 个**顺序依赖**的测试（`test_memory_portability` / `test_memory_stats`）。根因是
      `client` 夹具是 `scope="session"`——整个进程共用一个库，而它们断言的是「全局记忆表为空」。
      改成：用唯一内容 + `q` 过滤断言「没写进去」，以及**每个用例用全新租户**
      （`tenant_key(f"stats-{uuid4().hex[:8]}")`）。之前它们只在「前一个文件没写过记忆」时才是绿的
- [x] 补 `services/bridge` 的 **client 异常路径**（`client.py` 63.9% → **94%**）。
      新文件 `tests/integrations/test_bridge_client_errors.py` 覆盖：握手超时 / 被拒 /
      connection_id 不一致 / 协议版本不兼容、`_send` 未连接、请求超时与发送失败后的
      pending 清理、流式超时 / 缺 `stream_start` / 连接中途断开、`StreamHandle` 的
      「异常项要抛出」、`json_request` 的空体与非 JSON 体、`close()` 幂等
- [x] 补 `services/bridge/service.py`（63.5% → **99%**）。新文件
      `tests/integrations/test_bridge_service.py` 覆盖：地址归一化的四类非法入参、明文 http 的
      开关、`websocket_url` 的 scheme 切换、`instance_id` 的显式配置与派生、AAD 是否绑定
      租户+连接、建连的四类拒绝（未开启 / 缺 key / key 过长 / 超上限）、密钥确实加密且能解回、
      `delete_connection` 只对出站写审计、`mark_status` 的截断与清空、`connection_read` 不泄露
      `secret_ct` 且把 `capabilities` 收成字符串、`extract_items` 对五种形状的容错、
      `agent_group` 跳过坏条目并给 id 加前缀
- [x] 补 `services/bridge/tunnel.py`（78% → **95%**）。新文件
      `tests/integrations/test_bridge_tunnel.py` 覆盖：`Tunnel.send` 的三条失败路径、
      `drain` 取消派生任务、`handle_request` 的六种分支（无 request_id / 策略拒绝 /
      body 编码非法 / body 超限 / 普通缓冲响应 / SSE 流式 / 派发失败）、`_read_hello` 的
      两种拒绝、`serve_connection` 的握手拒绝（缺 hello / 协议不符 / connection_id 非法 /
      身份初始化失败）与 ping→pong 往返、`upsert_inbound` 的新建与更新
- [x] 顺手修掉 `tunnel.py` 里一个**真 bug**：响应体超过单帧上限时，注释写着「截断成 502」，
      但代码只设了 `error_text`、没改 `status_code`，最终会按 start 事件里的 200 把**截断过的**
      body 当完整响应发回去。已补 `status_code = 502`，并加了断言 502 的回归测试
- [ ] 补 `services/browser`——实测已从 59.5% 涨到 **75%**（原记的数字已过期）：参数校验、
      标签页解析、跳转复查、结果拍平这层用纯函数用例补齐（`tools.py` 65% → **85%**，
      新文件 `tests/tooling/test_browser_tool_args.py`）。剩下的是**真 CDP 依赖**的部分
      （`layout.py` 10% / `observation.py` 23% / `stability.py` 17% / `page_audit.py` 21% /
      `sessions.py` 82%）：要么接真浏览器，要么继续是盲区，投入产出比需要单独评估
- [x] `services/bridge` 的剩余分支：`tunnel.py` / `dispatch.py` / `protocol.py` / `ratelimit.py` /
      `manager.py` 全部补到 **100%**（原记的 78% / 89~91% 已过期）。新文件
      `tests/integrations/test_bridge_edge_branches.py`（24 条）覆盖：入站侧的错误分支
      （畸形帧跳过、静默判死、连续超限断开）、「失败也不能打断隧道」三条保证
      （审计失败、心跳写库失败、断开清理失败）、应用异常映射成 `bridge.error`、
      帧大小上限（bytes / str 两条）与「帧必须带 type」、令牌桶的 `rate <= 0` 不限流、
      manager 的启动恢复与重连守护与状态回写。bridge 包整体 **93% → 98%**，
      剩下的 16 行在 `client.py`（出站侧，要真 WS）。

### 三处「类型检查直接换来的修复」

- **`ErrorCode.PERMISSION_DENIED` 不存在**（`services/connectors/instances.py`）。运行时
  `ErrorCode` 只有 `FORBIDDEN`，那条分支一旦执行就是 `AttributeError` → 500。测试没抓到是因为
  路由层的权限依赖先把请求挡住了，服务函数里的分支根本走不到——回归测试因此改成直接调
  `require_writable`。
- **`LibraryStore.list` 遮蔽内建 `list`**。类体里定义的 `list` 方法会让**其后所有注解**里的
  `list[...]` 解析成那个方法，mypy 只能渲染成 `list?` 并报「不可迭代」。表面上像 8 个独立
  错误，实际是一个命名问题。`ConnectorService.list` 是同一个坑的第二例。
- **`(user_agent or None)[:300]`**（`services/identity/impersonation.py`）。没带 `User-Agent`
  的请求会 `None[:300]` → TypeError。`TestClient` 默认发 `testclient` 这个 UA，
  所以整条路径在测试里从来没被走到过。

