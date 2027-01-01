# 通用流程节点：http / form / delay / subflow

<!-- acceptance: workflow-general-nodes status: implemented -->
验收状态：**通用节点已落地**（[验收证据](../../acceptance/evidence/workflow-general-nodes.md)）

> 状态：**已实现**（V1.2）。代码：`backend/app/workflows/{dsl,nodes,graph,http_node}.py`，
> 迁移：无（复用 `workflow_executions.payload` 与 `workflows.version`）。
> 设计来源：[planned-backlog.md](../planning/planned-backlog.md) §6。

## 1. 问题

工作流原来只有 `agent / tool / branch / loop / approval / noop / script`：能调 Agent、
能跑脚本，但**不能调外部 HTTP、不能让人填表、不能等待、不能复用另一条工作流**。
这四类需求只能各写一个脚本，绕开 checkpoint、审计与重试。

## 2. 方案

节点仍走同一条 `advance()`：一个节点一次提交，进程挂了从 `node_state` 续跑。
新增的四种节点只是「多做一件事」或「挂起」，没有第二条执行语义。

| 节点 | 作用 | 挂起/完成 |
|---|---|---|
| `http` | 出网请求（GET/POST/PUT/PATCH/DELETE/HEAD） | 同步完成，输出状态/文本 |
| `form` | 人工填表 | 挂起 `waiting_form`，提交后续跑 |
| `delay` | 定时等待 | 挂起 `waiting_delay`，到点后台续跑 |
| `subflow` | 调用另一条工作流 | 父执行挂起 `waiting_subflow`，子执行完成后合并输出 |

### 2.1 HTTP：默认拒绝私网

`http_node.fetch_http`：

- 只允许 `http` / `https`；URL 不允许 userinfo（`user:pass@host`）；
- 默认拒绝环回、私网、链路本地、保留、组播与未指定地址（含 `169.254.169.254`）；
- **不跟随跳转**（`follow_redirects=False`），避免公网 URL 302 到 `127.0.0.1`；
- 可选主机白名单 `WORKFLOW_HTTP_ALLOWED_HOSTS`（逗号分隔，空 = 允许所有公网）；
- 请求头拒绝 `Host` / `Content-Length` / `Transfer-Encoding`；
- 响应按 `WORKFLOW_HTTP_MAX_RESPONSE_BYTES`（默认 256 KB）截断，`truncated` 标识；
- 超时 `WORKFLOW_HTTP_TIMEOUT_SECONDS`（默认 10 秒，节点可覆盖到 30）。

返回结构：`{status, ok, headers, text, bytes, truncated, url}`。非 2xx 不直接失败——
工作流可以用 `branch` 按状态码分流；只有网络错误、超时、私网拒绝才让节点失败，
且 `http_blocked` / `http_unresolvable` 不重试。

> DNS 重绑定防护的上限：解析结果里任一地址是私网就拒绝；没有做「固定解析结果直连 IP」。

### 2.2 form：挂起 + 提交

```yaml
- id: collect
  kind: form
  ask: 请补充发布信息
  fields:
    - {name: title, label: 标题, required: true}
    - {name: count, label: 数量, type: number}
    - {name: urgent, label: 加急, type: boolean}
    - {name: env, label: 环境, type: select, options: [staging, prod]}
```

- 运行到节点时进入 `waiting_form`，`payload.form` 带 `node_id / ask / fields / token`；
- `POST /api/v1/workflow-executions/{id}/form` 提交 `{values, token}`；
- 服务端按 `fields` 校验：必填、未知字段 422、number 转 float、boolean 归一化、
  select 必须在 options 里；
- 成功后节点输出 `{values, submitted_by}`，继续执行；
- token 可选，用于防止表单卡片被另一个执行复用。

### 2.3 delay：到点自动续跑

```yaml
- {id: wait, kind: delay, seconds: 300}
# 或：{kind: delay, until: "{{input.publish_at}}"}
```

- `seconds` 0..86400，或 `until` ISO 时间，二选一；
- 进入 `waiting_delay`，`payload.delay.resume_at` 记录绝对时间；
- 后台 `maintenance_loop` 每 `WORKFLOW_DELAY_SWEEP_TICK_SECONDS` 秒扫描到期执行，
  标记节点成功并续跑；服务重启后仍会继续（状态在 DB）。

### 2.4 subflow：复用另一条工作流

```yaml
- id: call_child
  kind: subflow
  workflow: 子流程名称或 id
  input: {topic: "{{input.topic}}"}
```

- 父执行进入 `waiting_subflow`，`payload.subflow` 记录目标与 `child_execution_id`；
- 子执行在**同一租户**内按 id 或名称解析，必须启用；输出合并为
  `{execution_id, output}`；
- 环检测：父执行携带 `subflow_chain`，目标已在链上直接 `subflow_cycle`；
- 深度上限 `WORKFLOW_SUBFLOW_MAX_DEPTH`（默认 5），超限 `subflow_too_deep`；
- 子流程自己挂起（form / delay / approval）时，父执行继续等；子流程结束后
  `_notify_parent` 唤醒父执行；后台也会周期性重试 `waiting_subflow`。

## 3. 状态与接口

新增执行状态：`waiting_form` / `waiting_delay` / `waiting_subflow`。
`GET /workflow-executions/{id}` 的 `form / delay / subflow` 字段直接来自 payload。

前端：
- 画布支持 11 种节点，新增节点有默认 spec 与检查器；
- 执行详情里表单按字段渲染并提交，delay 显示到期时间，subflow 显示子执行 id；
- 完整 headers/body/fields/input 仍可在 JSON 编辑器里写。

## 4. 配置

```bash
WORKFLOW_HTTP_TIMEOUT_SECONDS=10
WORKFLOW_HTTP_MAX_RESPONSE_BYTES=262144
WORKFLOW_HTTP_ALLOWED_HOSTS=
WORKFLOW_HTTP_ALLOW_PRIVATE=false   # 只给内网自托管/测试；生产不要开
WORKFLOW_SUBFLOW_MAX_DEPTH=5
WORKFLOW_DELAY_MAX_SECONDS=86400
WORKFLOW_DELAY_SWEEP_ENABLED=true
WORKFLOW_DELAY_SWEEP_TICK_SECONDS=5
```

## 5. 边界（明确不做）

- **不做节点热插拔**：节点类型是代码里的静态集合，不提供运行时 `register(kind)`。
- **不做并行网关 / BPMN**：并行仍是「一个节点出两条边」，汇聚仍是「等所有前驱」。
- **不跟随 HTTP 跳转**、不解析 HTML、不做重试策略配置（用节点级 `retry`）。
- **form 不做文件上传 / 富文本**：字段只有 text / textarea / number / boolean / select。
- **delay 不是 cron**：只做一次等待；周期任务用 `cron`。
- **subflow 不跨租户**，也不能递归调用自己（环检测）。
- **确定性重放**：HTTP 的响应不缓存；重跑会重新请求。需要幂等由上游保证。

## 6. 验证

`backend/tests/workflows/test_workflow_general_nodes.py`：

- DSL 校验：四种节点的必填字段、非法协议、delay 二选一；
- HTTP：MockTransport 正常响应/截断/不跟随 302/拒绝私网/拒绝 userinfo；
- form：挂起、必填校验、类型转换、提交后续跑；
- delay：挂起、到期续跑、节点输出；
- subflow：子流程执行与输出合并、自引用环被拒绝；
- 原有 `test_workflow_dsl/script/workflows` 全部通过。
