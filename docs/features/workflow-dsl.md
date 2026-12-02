# 工作流 DSL 与步骤级续跑

> 对标：Octop 的 `infra/agents/experts/library/multi-agent-orchestrator`（prompt 级 DAG）、
> `infra/agents/teams`（内存态派发）；本项目 `docs/requirements.md:41` FR-Workflow
> 状态：**设计稿**（未实现。`workflow_executions` 表已建，见
> `backend/alembic/versions/f5c18e3a7b90_add_workflow_executions.py`）

## 1. 要解决什么

现在「多步骤任务」只能靠一个 Agent 自己发挥：工具循环有轮次上限，步骤之间的先后、
分支、汇聚全在模型上下文里。要把一次确定的业务流程跑成可复现的东西，目前只能写外挂脚本
反复调 API。

三个缺口，缺一不可：

1. **没有可保存、可校验的流程定义** —— 流程只存在于 prompt 文字里；
2. **没有步骤边界** —— 进程一崩，只知道「这一轮跑到哪」，不知道「这个流程跑到哪个节点」；
3. **没有节点级重试/跳过** —— 失败只能整轮重来，代价随步骤数线性放大。

## 2. 根因

- **执行单元错位。** 执行单元是 `Run`（一次对话轮次的模型循环），不是流程。
  `Run.checkpoint`（`backend/app/models/entities.py:496`）存的是 `messages` 列表，
  当前只在人工审批暂停时用到（`backend/app/services/agent_runtime.py:696`），
  语义是「恢复这段对话」，不是「恢复这个流程」。两者不能互相冒充：对话恢复要保证
  同一批 `tool_calls` 全部补齐结果，流程恢复只需要知道哪个节点已完成。
- **没有定义表。** `WorkflowExecution`（`backend/app/models/entities.py:164`）是执行记录，
  `payload` / `output` 是无 schema 的 JSON，装不下「节点图 + 变量引用 + 边条件」。
- **编排能力是散的。** cron 只做单 Agent 定时（`backend/app/services/cron_scheduler.py`），
  subagents 只做一次派生，teams 只做 coordinator→member 派发。三者都不会把节点
  聚合进同一个 DAG，也没有共同的进度视图。

对比 Octop：它的多步编排写在
`infra/agents/experts/library/multi-agent-orchestrator/SOUL.md` 里，让模型自己拆步、
自己声明 `depends_on`、自己派发给子 Agent。**DAG 是 prompt 约定，不是数据结构**——
所以它不需要编辑器，也拿不到节点级续跑。它团队派发的在途状态同样是内存态
（`infra/agents/teams/jobs.py` 注释原文：*Lost on process restart*）。

## 3. 方案

### 3.1 定义用 YAML/JSON，不引入图数据库

一份 DSL 一个 `Workflow` 对象（新表），内容就是节点 + 边 + 变量：

```yaml
name: 周报生成
nodes:
  - id: fetch
    kind: agent
    agent: collector
    input: { query: "{{trigger.week}}" }
    output: raw
  - id: pick
    kind: branch
    when: "{{fetch.count}} > 0"
    then: [summarize]
    else: [notify_empty]
  - id: summarize
    kind: parallel
    branches: [draft, stats]        # 两支并发，汇聚后继续
    join: all
    output: summary
  - id: approve
    kind: approval
    ask: "发布前确认：{{summary.title}}"
  - id: publish
    kind: tool
    tool: publish_report
    input: { body: "{{summary.body}}" }
    retry: { max: 3, backoff: exponential }
```

节点类型先固定 6 个：`agent` / `tool` / `branch` / `parallel` / `loop` / `approval`。
每个节点都是**纯函数式执行器**：`(inputs, ctx) -> outputs | suspend`，不允许节点内部
自己写调度。这样 6 个节点就能覆盖顺序、并行、条件、循环、审批、重试，
与 FR-Workflow 一一对应。

### 3.2 执行：把节点进度写进 `workflow_executions`

复用已建的表，但字段语义要说清（迁移里需要补一列）：

| 字段 | 语义 |
|---|---|
| `payload` | DSL 快照 + 变量表（冻结，改流程不影响在跑的实例） |
| `step` | 已完成节点数（保留，用于人读的进度） |
| `current_node` | **新增**：正在执行的节点 id；续跑从这里开始 |
| `status` | `pending/running/waiting_approval/succeeded/failed` |

幂等键是 `(execution_id, node_id, attempt)`：节点写自己的输出前先落一条事件，
重放时已成功的节点直接读输出，不重跑。这是「杀死进程后从断点继续」的唯一依据。

不新增调度框架：一个 `WorkflowExecutor` 循环 + 一个 `execute_node` 分发函数就够。
持久化是 `WorkflowExecution`，事件流仍写 `RunEvent`。

### 3.3 与既有治理链的关系（这是本方案的重点，不是配套）

- **工具类节点**仍然走 `tool_gateway` 的注册 → JSON Schema → policy → 审计 → 执行，
  不因为是工作流调用就跳过任何一层；
- **审批节点**复用 `services/approvals.py` 的暂停/续跑语义，不新造审批通道；
- **审计**每个节点一条事件，带 `execution_id` + `node_id`，让审计链能回答
  「这次发布是谁批的、第几步走的」；
- **成本**按 execution 汇总节点级用量，`RunCost` 的口径不变。

一句话：**节点是受治理对象，不是 prompt 里的一句话。** 这与 Octop 的差别不在于有没有 DAG，
而在于 DAG 上的每一步能不能被审计、被计费、被策略拦。

### 3.4 观测：先从 DAG 生成 mermaid

`GET /workflows/{id}/diagram?format=mermaid` 返回文本，前端贴进已有的 markdown 渲染即可。
只读、零依赖、能贴进文档和审计报告。交互式画布不在本期（见 §4）。

## 4. 边界（明确不做）

1. **不做拖拽画布。** 编辑入口先只有 DSL 文本 + schema 校验 + 试运行。理由是编辑器成本
   集中在每节点配置表单与连线合法性，而当前用户是开发者（SDK/CLI 已就绪）。
2. **不做通用流程引擎。** 节点只能调 Agent 和工具，不做 HTTP 节点、不做脚本节点、
   不做人工填表。范围一旦放开就会变成低代码平台。
3. **不在本期做分布式调度。** 单进程 + 数据库 checkpoint 已经能覆盖「重启续跑」；
   Temporal 仍留给 V0.5，前提是 DSL 真的有人在用。
4. **不引入新的抽象层。** 不写「引擎」「运行时」「插件化节点体系」。6 种节点、
   一个 executor 函数、一个纯函数分发表。
5. **不做变量表达式的图灵完备。** 只支持 `{{path}}` 取值和比较运算，不做函数、
   不做循环变量作用域嵌套。

## 5. 验收

- 一条 5 节点流程：`agent → branch → parallel(2) → approval → tool`，
  在 `approval` 处 `kill -9` 进程，重启后从 `approval` 继续，不重跑前三步；
- 分支条件为假时走 `else` 分支，事件流里能看到判定原因；
- 并行两支中一支失败、`join: all` 时整个节点失败但已完成分支的输出保留；
- 重试超过上限后节点失败，`error_code` 落在执行记录上，可人工重试单节点；
- 每个节点各有一条审计事件，哈希链可校验。

## 6. 规模

后端约 1.5–2k 行（DSL 校验、executor、6 个节点执行器、路由、mermaid 生成）+ pytest。
前端本期只加一个「流程」视图：列表、DSL 编辑框、执行记录、mermaid 预览。
