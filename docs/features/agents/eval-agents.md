# 评测 Agent 与工作区隔离

> 状态：已实现。
> 代码：`app/evals/__init__.py`（命名约定）、`app/evals/runner.py`、`api/v1/agents/crud.py`（`include_eval`）、
> `services/agents/catalog/default_agent.py`、`frontend/src/stores/workspace/index.ts`、`frontend/src/layout/WorkspaceShell.tsx`。

## 1. 问题

跑一次评测，工作区里就多出几条这样的记录：

```
eval:tools:未授权时工具被拒绝但运行继续
eval:tools:显式放行后工具可执行
eval:baseline:回复完整落库
```

它们混在真实 Agent 里，占满聊天页顶部的 Agent 条，看着像数据被污染了。
实际每次 `python -m app.evals --suite ...` 都会这样——runner 的每个用例都要
走真实的 `POST /api/v1/agents` 建一个 Agent，这样评测测的才是平台本身
（鉴权、工具治理、运行记录），而不是一个 mock 壳子。

## 2. 根因

评测把「被测对象」和「评测产物」放在了同一个命名空间里，且产物没有身份标识：

- 创建接口只收 `name` / `system_prompt`，runner 唯一能留下的痕迹就是名字；
- 列表接口不做任何区分，`eval:` 开头的记录和用户手建的 Agent 一视同仁。

## 3. 方案

### 3.1 命名约定即身份

`eval:` 前缀保留给评测（`EVAL_AGENT_PREFIX`，定义在 `app/evals/__init__.py`）。
runner 用 `eval_agent_name(suite, case)` 生成名字，API 用 `is_eval_agent_name(name)`
识别，两边引用同一个常量，不会各写一份字符串。

`AgentRead.is_eval` 是从名字派生的 `computed_field`，前端据此分组。

**为什么不加一列 `is_eval`**：加列要一套迁移 + 一个公开的创建字段（`AgentCreate`
里多出个客户端可写的「把我藏起来」开关），而这类记录本来就只由 runner 创建，
名字是它唯一能控制的输入。零迁移换来同样的隔离效果，代价是 `eval:` 成为保留前缀
（见 §4）。

### 3.2 列表默认不含评测 Agent

`GET /api/v1/agents` 增加 `include_eval: bool = false`：

| 参数 | 行为 |
|---|---|
| 不传 | 过滤掉 `eval:` 前缀的记录，`total` 一起变——分页不会出现「第 2 页才冒出评测记录」 |
| `include_eval=true` | 返回全部，用于排查评测、写清理脚本 |

两条取数路径（直接分页 / ABAC 规则命中后先取全量再切页）共用同一个条件列表，
否则总数和列表会对不上。

### 3.3 空租户判断看「真实 Agent」

`ensure_default_agent` 的「这个租户一个 Agent 都没有」原本数的是全部行。只跑过评测的
租户会因此拿不到默认 Agent，进工作区仍然是一片空白。现在它只数非 `eval:` 的记录。

### 3.4 前端：默认收起 + 一个展开开关

工作区 Agent 条只渲染真实 Agent；有评测记录时条尾多一个 `评测 Agent (n)` 的胶囊按钮，
点开才把它们并进条里（评测记录排后面、字重更轻、按钮虚线描边），再点收起。

store 里分成两组：`agents` 与 `evalAgents`，`toggleEvalAgents()` 负责展开/收起。
**收起时如果正停在某个评测 Agent 上，选中项回落到第一个真实 Agent**——否则会留下
一个列表里看不见、却仍决定聊天页行为的选中项。加载时同理：`activeAgentId` 落在评测组
且开关是关的，也不保留。

## 4. 边界（不做什么）

- **不删数据**：评测记录仍然完整留在库里，历史运行、会话、审计都能查；只是默认不展示。
- **不隐藏其它资源**：评测建的会话/运行/产物照旧可见（会话标题就是用例名，一眼能认出）。
  真要连这些一起隔离，应该给评测单开租户，那是另一个改动。
- **不做自动清理**：`eval:` 记录会不会堆积取决于跑套件的频率，删不删是运维决定。
  需要时 `GET /agents?include_eval=true` 拿到 id，再走 `DELETE /api/v1/agents/{id}`。
- **不做「评测分组页」**：一个开关够用；在 Agent 管理页再铺一套筛选是重复。

## 5. 验证

- `tests/agents/test_agents_api.py::test_eval_agents_are_hidden_from_the_list_by_default`
- `tests/agents/test_agents_api.py::test_ensure_default_ignores_eval_agents`
- `tests/platform/test_evals.py`（runner 仍按约定的名字建 Agent，套件照常跑通）
- `frontend/src/stores/workspace/workspace.test.ts`（分组、默认不选评测、收起时回落）
