# 工作流 DSL 与步骤级续跑

<!-- acceptance: workflow-general-nodes status: implemented -->
验收状态：**通用节点已落地**（[验收证据](../../acceptance/evidence/workflow-general-nodes.md)）

> 对标：Octop 的 `infra/agents/experts/library/multi-agent-orchestrator`（prompt 级 DAG）、
> `infra/agents/teams`（内存态派发）；本项目 `docs/requirements.md:41` FR-Workflow
> 状态：**已实现**（后端执行器 + 定义/执行接口 + 只读 mermaid 视图；
> **React Flow 拖拽画布已实现**，见 §6.2）

## 1. 要解决什么

「多步骤任务」原先只能靠一个 Agent 自己发挥：工具循环有轮次上限，步骤之间的先后、
分支、汇聚全在模型上下文里。要把一次确定的业务流程跑成可复现的东西，只能写外挂脚本
反复调 API。

三个缺口，缺一不可：

1. **没有可保存、可校验的流程定义** —— 流程只存在于 prompt 文字里；
2. **没有步骤边界** —— 进程一崩，只知道「这一轮跑到哪」，不知道「这个流程跑到哪个节点」；
3. **没有节点级重试/跳过** —— 失败只能整轮重来，代价随步骤数线性放大。

## 2. 根因

- **执行单元错位。** 执行单元是 `Run`（一次对话轮次的模型循环），不是流程。
  `Run.checkpoint`（`backend/app/models/entities.py:520`）存的是 `messages` 列表，
  只在「工具审批暂停」时用到（`backend/app/services/agents/runtime/agent_runtime.py:696`），
  语义是「恢复这段对话」，不是「恢复这个流程」。两者不能互相冒充：对话恢复要保证
  同一批 `tool_calls` 全部补齐结果，流程恢复只需要知道哪个节点已完成。
- **没有定义表。** `WorkflowExecution` 最初只是执行记录，`payload` / `output` 是无
  schema 的 JSON，装不下「节点图 + 变量引用 + 边条件」。
- **编排能力是散的。** cron 只做单 Agent 定时（`backend/app/services/scheduling/scheduler.py`），
  subagents 只做一次派生，teams 只做 coordinator→member 派发。三者都不会把节点
  聚合进同一个 DAG，也没有共同的进度视图。

对比 Octop：它的多步编排写在
`infra/agents/experts/library/multi-agent-orchestrator/SOUL.md` 里，让模型自己拆步、
自己声明 `depends_on`、自己派发给子 Agent。**DAG 是 prompt 约定，不是数据结构**——
所以它不需要编辑器，也拿不到节点级续跑。它团队派发的在途状态同样是内存态
（`infra/agents/teams/jobs.py` 注释原文：*Lost on process restart*），
HITL 待审批记录也在内存里（`infra/gateway/hitl/store.py` 首行：*In-memory registry*）。

## 3. 定义：一份数据，两种写法

一份 DSL 就是一个对象：`name` / `nodes` / `edges` / `output`。存进 `workflows.spec`，
接口收 JSON，`parse_text()` 也收 YAML（`PyYAML` 已是依赖）。

```yaml
name: 周报生成
nodes:
  - id: fetch
    kind: agent
    agent: collector                 # agent id 或名称
    prompt: "整理 {{input.week}} 的进展"
    retry: { max: 3, backoff: exponential }
  - id: gate
    kind: branch
    when: "{{fetch.count}} > 0"
    then: [summarize]
    else: [notify_empty]
  - id: summarize
    kind: loop
    over: "{{input.sections}}"       # 也可以写 times: 3
    max: 10
    step: { kind: agent, agent: writer, prompt: "改写：{{item}}" }
  - id: confirm
    kind: approval
    ask: "确认发布：{{summarize.count}} 段"
  - id: publish
    kind: noop
edges:
  - { from: fetch, to: gate }
  - { from: summarize, to: confirm }
  - { from: notify_empty, to: confirm }
  - { from: confirm, to: publish }
output:
  body: "{{summarize.items}}"
```

**七种节点，只有一个图语义：**

| kind | 做什么 | 出边 |
|---|---|---|
| `agent` | 调 `AgentRuntime`；`session: shared` 时同执行内共用一条会话 | 默认 |
| `tool` | 调 `ToolGateway`（注册→Schema→Policy→审计） | 默认 |
| `branch` | 求值 `when`（支持白名单函数/下标/三元） | `then` / `else`（端口 true / false） |
| `loop` | 对内联 `step` 迭代 `over` / `times` | 默认 |
| `approval` | 挂起等人 | 默认（批准后） |
| `script` | 在隔离执行器里跑 Python，stdout 作为输出；默认需审批 | 默认 |
| `noop` | 透传 / 汇聚点 | 默认 |

`script` 的代码不在后端进程内执行，详见
[workflow-expressions-and-script.md](workflow-expressions-and-script.md)。

**并行与汇聚不设专门节点**：一个节点出两条边就是并行，一个节点进两条边就是等全部前驱。
少一种节点，少一类「并行节点的 join 语义和边语义打架」的 bug。
`loop` 也因此不做回边——它是节点内部的迭代，图始终是无环的，校验期就能拒掉环。

**会话归属是一条显式选择**：默认每个 `agent` 节点独立开会话，节点之间只能靠
`{{node.text}}` 传字符串；写「草稿 → 批评 → 改写」这类流程时，第二轮看不到第一轮
的对话，模型也就没有「我刚写过什么」的上下文。所以 `agent` 支持 `session: shared`，
让同一次执行里的 Agent 节点接着说。**但不同 Agent 不共用**：会话绑定 `agent_id`，
复用别人的会话会让运行时按错误的 Agent 拼上下文，因此 agent 变了就重开一条。

## 4. 执行：一个节点，一次提交

`backend/app/workflows/`（DSL 本身已抽成独立包 `packages/workflow-dsl/`）：

| 文件 | 职责 |
|---|---|
| `packages/workflow-dsl/src/prism_workflow_dsl/__init__.py` | 解析、校验（kind/引用/环）、糖展开、`{{path}}` 解析、条件求值、mermaid |
| `nodes.py` | 十一种节点的执行器（只做事，不管重试与调度） |
| `http_node.py` | HTTP 节点：SSRF 防护、超时、响应截断 |
| `graph.py` | 就绪判定、跳过传播、重试、审批挂起、提交与续跑 |
| `execution.py` | 线性（`agent_run`）与节点图（`workflow_run`）共用一个 `advance()` 入口 |
| `backends.py` | 进程内 / Temporal，两者都只会「反复调 advance」 |

三条规则是设计的全部：

1. **就绪 = 前驱全部有结论。** 没有前驱的是入口；
2. **跳过也要落结论。** 分支没走的那一支记为 `skipped`，否则下游汇聚会永远等它；
3. **一次 advance 最多推进一个节点，然后提交。** 进程死在任意位置，最多丢当前节点；
   续跑从 `node_state` 里没跑完的那个继续，已完成的节点不重跑。

进度落在 `workflow_executions`：`current_node` + `node_outputs` +
`payload.spec`（**开跑时冻结的 DSL 快照**，改定义不影响在跑的实例）+ `step`。
`payload.node_state` 记每个节点的 `{status, port}`。

`retry` 只对可恢复失败生效（`node_interrupted` / `agent_not_found` /
`node_input_invalid` / `tool_requires_approval` 不重试），上限 10 次。

**幂等**：节点用确定性的 `run_id = wfx_{execution}_{node}`。同 id 的 `Run` 已存在
说明上一次死在节点中间——停下来报 `node_interrupted`，**不自动重跑**：重跑会重复
产生消息与费用。这条和 V0.4 的 `respond` 步是同一条原则。

## 5. 治理：节点不是后门

- `agent` 节点走同一个 `AgentRuntime`（同样的上下文拼装、同样的工具循环）；
- `tool` 节点走同一个 `ToolGateway`：注册校验 → JSON Schema → Policy → 审计 → 执行。
  **不写 `agent` 的工具节点没有授权主体，会被 deny-by-default 拦掉**——这是刻意的，
  策略是按 Agent 授权的；
- 节点失败/审批/续跑都写审计（`workflow.definition_*` / `workflow.run_started` /
  `workflow.approved` / `workflow.rejected` / `workflow.resumed`）。

一句话：**节点是受治理对象，不是 prompt 里的一句话。** 与 Octop 的差别不在有没有 DAG，
而在于 DAG 上每一步能不能被审计、被计费、被策略拦。

## 6. 接口

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/workflow-definitions` | 建定义（DSL 在这里校验，失败 422） |
| GET/PATCH/DELETE | `/workflow-definitions[/{id}]` | 列表/详情/改/删（改 spec 才 +version） |
| POST | `/workflow-specs/validate` | 只校验不落库（编辑器用） |
| GET | `/workflow-definitions/{id}/diagram` | mermaid 文本 |
| POST | `/workflow-definitions/{id}/runs` | 跑一次，202 + 轮询 |
| GET | `/workflow-executions[/{id}]` | 执行列表 / 详情（含 node_outputs、approval） |
| POST | `/workflow-executions/{id}/resume` | 续跑 |
| POST | `/workflow-executions/{id}/approve` | 批准/拒绝（可带 token） |

路径刻意与 V0.4 的 `/workflows/{execution_id}` 分开：一个路径参数同时要命中「定义」和
「执行」两张表，只能靠注册顺序决定——这种隐式约定迟早出事。

前端：`frontend/src/features/workflows/WorkflowsPanel.tsx`，定义用 JSON 文本编辑、
图用 mermaid 只读渲染、执行详情里批准/拒绝/续跑。

### 6.2 拖拽画布（React Flow）

**两条编辑路径，一份数据。** 画布和 JSON 编辑器改的是同一个 `spec`：
画布存的是「糖」形态（`next` / `then` / `else`），后端 `dsl.load()` 会展开成边表再执行；
两条路互相同步——画布保存后 JSON 里就是同一份定义，反之亦然。

| 文件 | 职责 |
|---|---|
| `frontend/src/features/workflows/workflowGraph.ts` | **纯函数**转换层：DSL ↔ 图；无 React、无 DOM |
| `frontend/src/features/workflows/workflowGraph.test.ts` | 转换层单测（24 条） |
| `frontend/src/features/workflows/WorkflowCanvas.tsx` | 画布主体：节点面板、连线、配置、保存 |
| `frontend/src/features/workflows/WorkflowNodeCard.tsx` | 节点卡片与端口 |
| `frontend/src/features/workflows/workflowCanvas.css` | 样式（跟随主题变量，浅色/深色都可读） |

**为什么转换层要抽成纯函数。** 画布最难的不是拖拽，是「图」和「DSL」两套形状的对齐。
这段转换一旦写错，用户排的图和存进库的 spec 就是两回事——而且**校验期不一定报错**
（糖展开后可能恰好合法，只是语义错了）。抽成纯函数才能直接单测。

**端口是语义核心。** DSL 里只有 `branch` 有条件出边（端口 `true` / `false`），
其它节点的出边没有端口。画布用 `sourceHandle` 表达端口：分支节点渲染两个出口
（「是」/「否」），其它节点一个（id 固定 `out`，与后端 `dsl.DEFAULT_PORT` 一致）。
后端 `dsl._validate_edges` 规定「只有 branch 能带条件端口，branch 的出边必须落在
then / else 上」——端口画错就 422。

**边还原成糖。** 画布存的是 `next` / `then` / `else`，不是展开后的边表。
这样存进库的 spec 和手写 YAML 一样可读。

**坐标不进执行语义。** 节点坐标存在节点的 `position` 字段里。后端不解释它
（`dsl.load()` 只认 `id` / `kind` 和各 kind 的必填字段，`position` 属于
「其余字段」原样带过），但会原样存下来——刷新后布局还在。
后端行为由 `backend/tests/workflows/test_workflow_dsl.py` 的 `test_position_*` 四条锁住。

**校验只有一份。** 画布**不自建**校验规则：后端才是权威（它查环、查引用、
查 kind 合法性、查分支端口）。画布只拦两类「画布上立刻能看出来、且存下去必然 422」
的错——自环、重复边、无出边的分支；其余交给「校验」按钮打后端，
避免前后端两套规则各说各话。

**边界**：不做节点模板、不做节点分组、不做子流程嵌套（`loop` 的循环体是节点内的
`step`，不是画布上的节点）、不做画布上的版本历史。画布不做领域逻辑——
它只改 spec，跑的还是同一个执行器。

### 6.1 不用画布怎么用：CLI 是主路径

既然不为「不懂 schema 的人」做编辑器，命令行就必须顺手。`spec` 可以是 JSON 对象，
也可以是 JSON / YAML **文本**——解析与校验只有服务端一份实现，客户端不为输入格式装库。

```bash
# 定义：写文件、校验、保存
agent-platform workflow validate --file weekly.yaml          # nodes=5 edges=4
agent-platform workflow create --name 周报生成 --file weekly.yaml
agent-platform workflow list
agent-platform workflow diagram <workflow_id>                 # 输出 mermaid

# 运行：可等结果，也可只拿 id
agent-platform workflow run <workflow_id> --input '{"week":"W49"}'
agent-platform workflow run <workflow_id> --file input.json --wait --timeout 300

# 执行：列表 / 详情 / 续跑 / 审批
agent-platform workflow executions --status waiting_approval
agent-platform workflow status <execution_id>
agent-platform workflow approve <execution_id> --reason "可以发"
agent-platform workflow approve <execution_id> --reject --reason "数据不对"
agent-platform workflow resume <execution_id>
```

`workflow run --wait` 在 `failed` 时返回退出码 1，脚本里可以直接
`if ! agent-platform workflow run ... --wait; then ...`。

Python SDK 同名方法：`create_workflow` / `validate_workflow` / `run_workflow` /
`list_workflow_executions` / `approve_workflow_execution`（见
[sdk-cli.md](../integrations/sdk-cli.md)）。

## 7. 边界（通用节点与表达式、脚本节点均已完成）

1. **画布只改 spec，不改语义。** 拖拽画布已实现（见 §6.2），但它不是「另一种工作流」：
   画布存的就是同一份 DSL，后端执行的是同一份 spec。画布不做节点模板、不做分组、
   不做子流程的画布内嵌套（`subflow` 节点引用另一条工作流，而不是把子图铺开）、
   不做画布上的版本历史。**CLI 仍是主路径**——画布解决的是
   「看得见、改得动」，不是「更方便批量生成」。
2. **通用节点已落地。** `http` / `form` / `delay` / `subflow` 与脚本节点共用同一个
   checkpoint/续跑模型，见 [workflow-general-nodes.md](workflow-general-nodes.md)。
   它们不是「任意插件」：节点类型仍是代码里的静态集合，第三方不能热加载新 kind。
3. **不做分布式调度。** 单进程 + DB checkpoint 已覆盖「重启续跑」；Temporal 适配层复用
   同一个 `advance()`，属于部署选项而不是新语义。
4. **节点分发表是静态的。** 十一种节点、一个 executor、一个分发表；没有运行时
   `register(kind)` 热插拔。要加节点仍然要改代码、测试与文档。
5. **表达式仍不做图灵完备。** 已扩成「可判定、必定停机」的表达式（白名单函数 /
   下标 / 三元），但**没有循环、递归、赋值**；真正的图灵完备走隔离执行器里的
   `script` 节点（超时 + 资源上限 + 默认审批），见
   [workflow-expressions-and-script.md](workflow-expressions-and-script.md)。

## 8. 验收（`backend/tests/workflows/test_workflow_dsl.py` + `test_workflow_canvas_spec.py` + `test_sdk_cli.py` 里 9 条工作流用例）

- 分支：走 `then` 时 `else` 支被记为跳过，下游汇聚照常跑（真值/假值各一条）；
- 并行：一出两进，两支都完成后汇聚节点才跑；
- 会话：`session: shared` 的两个节点落在同一条会话、第二次调用能看到第一次的上下文；
  默认各自开会话；`session` 取别的值在 422 阶段就被拒；
- 审批：跑完前置节点后停在 `waiting_approval`，`publish` 未执行；批准后从审批节点继续，
  拒绝则整条执行 `failed / approval_rejected`，token 不匹配 409；
- 续跑：把 `node_state` 拨回两步前，续跑只补后两步，已完成节点的产出不变；
- 治理：未授权的工具节点 `policy_denied`；`node_interrupted` 不自动重放；
- 定义：环 / 未知 kind / 悬空边 / 分支裸 `next` 均 422；`version` 只在 spec 变化时 +1；
  已开跑的实例按冻结快照跑完；
- 边界：停用的定义不能发起运行；跨租户 404；viewer 不能建定义；后端配置错误不留孤儿执行记录；
- CLI：`validate` / `create --file` / `run --wait`（失败退出码 1）/ `approve --reject` /
  `diagram` 的输出与参数传递；`--input` 不是合法 JSON 时退出码 2。

**画布部分**（`frontend/src/features/workflows/workflowGraph.test.ts` 26 条 +
`backend/tests/workflows/test_workflow_canvas_spec.py` 5 条）：

- 转换：DSL → 图 → DSL 语义不变；往返两次结果稳定（幂等）；糖（`next` / `then` / `else`）
  正确展开成边、又正确还原成糖；
- 端口：分支的两条边落到 `true` / `false`，其它节点是默认端口；
  分支上误连的普通端口被忽略（否则后端必 422）；
- 坐标：`position` 过校验、归一化后仍在、刷新不丢布局；坐标不进执行语义
  （有无坐标跑出来的节点产出集合一致）；
- 一致性：后端**原样接受**前端生成的 spec（fixture 由前端用例生成，不是手抄），
  糖展开后的端口与语义对得上；分支出边被删光时后端拒收；
- 本地拦截：自环、重复边、无出边的分支在画布上就提示，不等用户点保存。
