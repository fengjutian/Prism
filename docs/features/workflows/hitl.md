# 人工审批（HITL）

> 对标：Octop 的 `infra/gateway/hitl`、`agents/security/hitl_session`
> 状态：**已实现**（含多级审批与超时自动拒绝）

## 1. 要解决什么

有些工具（写文件、发消息、执行命令、花钱的接口）不该由模型自己决定就执行。
需要一个人先看一眼参数，点批准或拒绝。纯前端拦不住——模型走的是服务端工具链，
所以"暂停点"必须在服务端。

高风险动作往往不该由一个人说了算：发布、转账、删库这类操作需要**串行**经过
主管、安全负责人等几道确认。同时，审批不能无限期挂着——没人在的时候，
运行应该自己收尾，而不是永远停在 `waiting_approval`。

## 2. 语义

- `ToolDefinition.requires_approval=True` 的工具，每次执行前都会停；
- `ToolDefinition.approval_flow_id` 非空（或命中的策略规则带
  `approval_flow_id`）时，按审批链**逐级**通过；
- 策略仍然是**先判**的：策略拒绝就直接拒绝，不会进入审批（审批不是绕过策略的通道）；
- 每一级批准写一条 `ToolApprovalDecision`；**最后一级**通过后才执行工具，
  把结果回灌给模型，**从检查点续跑同一个 run**；
- 任一级拒绝 → 不执行，把"被拒绝"作为工具结果回灌，让模型自己收尾；
- 超过 `APPROVAL_TTL_SECONDS`（默认 24 小时）未处理 → 自动 `expired`，
  运行以 `approval_expired` 失败（不额外调模型，没人在等结果）；
- 审批结论（谁、哪一级、什么时候、什么理由）进审计，且**不能被二次决定**（409）。
- 没有引用流程的工具保持单步审批——等价于只有一步的流程，旧数据无感。

## 3. 三个关键设计

**① 检查点在数据库里，不依赖进程存活。**
暂停时保存模型消息、原始用户消息 ID 和工具调用轮次，把 run 置为
`waiting_approval`。服务重启后可以从检查点恢复。
旧检查点缺少消息 ID 时，从运行开始到首个启动事件之间查找唯一的用户消息，
没有启动事件时使用首次暂停作为上界。无法唯一定位时，审批接口返回 409 并保留待审批状态。

**② 同一批 tool_calls 必须全部补齐结果。**
检查点保留模型的 `assistant(tool_calls)` 消息及已完成的工具结果。续跑会为每个
`tool_call_id` 保留或补齐 tool 消息。已完成的结果直接复用，被批准的调用使用实际执行结果，
其余尚未完成的调用经过网关，可能再次触发审批。

**③ 一次逻辑调用只留一条调用记录。**
批准后重放会带上原 `invocation_id`，网关复用那条 `ToolInvocation`，
不会出现"pending_approval + succeeded"两行。

## 3.5 多级审批与超时

**审批链是配置，审批实例是快照。**

- `ApprovalFlow` + `ApprovalFlowStep` 定义串行步骤：
  `{title, required_roles[], required_user_ids[]}`。任一项为空表示不限制；
  两者都给时满足其一即可。
- 工具上配默认流程，命中的 `PolicyRule` 可以覆盖它（更具体的规则优先，
  与策略本身的匹配口径一致）。
- 审批实例创建时把步骤**复制**进 `ToolApproval.steps`。之后改流程、删流程，
  都不会改变已经在等审批的那一次调用——否则「审批到一半规则变了」会变成
  不可解释的状态。
- `current_step` 指向下一步；每批一次只推进一级，`ToolApprovalDecision`
  记录 `(approval_id, step)` 唯一结论。
- 权限：每一步按 `required_roles` / `required_user_ids` 校验；平台超管可以代批
  （审计记 `platform_admin=true`）。整个决策端点仍要求 `write:agents`。

**超时回收**与配额回收同构：后台循环用条件 UPDATE 抢占
`status=pending AND expires_at < now`，与人工审批并发时只有一方生效；
到期后写 `tool.approval.expired` 审计、终止运行；审批记录保留，不删除。

## 4. 交互形态

| 入口 | 行为 |
|---|---|
| `POST /conversations/{id}/messages` | 需要审批时返回 **202** + `{run_id, approval_id, tool, step, total_steps, step_title, expires_at}` |
| 流式 `/messages/stream` | 发出 `run.waiting_approval` 事件后结束本次流；run 停在 `waiting_approval` |
| `GET /approvals?status=pending` | 待审批列表（含 `steps` / `current_step` / `expires_at`） |
| `GET /approvals/{id}` | 详情：带每一步的 `decisions` |
| `POST /approvals/{id}/approve` | 通过当前级；不是最后一级返回 202，最后一级执行并续跑 |
| `POST /approvals/{id}/reject` | 任一级拒绝，不执行，回灌拒绝原因后继续 |
| `GET/POST/PATCH/DELETE /approval-flows` | 审批链配置（`write:policy` 写，`read` 读） |

前端审批卡片显示「第 X/Y 步 · 标题」和截止时间；不是最后一步时按钮是
「批准本步」，最后一步是「批准并执行」。

## 5. 本版边界

- **不做"部分批准"**：同一批 tool_calls 里如果两个都要审批，会依次产生两条待审批记录。
- **审批人只需要 `write:agents`**，没有独立的审批人角色；细粒度靠每一步的
  `required_roles` / `required_user_ids`。
- **串行，不做并行会签**；要"任一角色可批"就把这些角色放在同一步。
- **不做审批转交、不做超时提醒**；超时只会自动拒绝。
- **超时后不调模型收尾**：运行直接失败。要"让模型说句话"就得在没人等待时
  再花一次模型调用，代价与收益不匹配。

## 6. 实现位置

| 关注点 | 位置 |
|---|---|
| 审批门（网关层） | `backend/app/services/tooling/core/gateway.py` |
| 暂停/续跑/检查点 | `backend/app/services/agents/recovery/run_checkpoint.py` |
| 审批链、决策、超时回收 | `backend/app/services/governance/approvals.py` |
| 审批接口 | `backend/app/api/v1/governance/approval.py` |
| 审批链配置接口 | `backend/app/api/v1/governance/approval_flow.py` |
| 数据模型 | `ToolApproval`、`ToolApprovalDecision`、`ApprovalFlow`、`ApprovalFlowStep` |
| 前端 | `frontend/src/features/approvals/ApprovalPanel.tsx` |

## 7. 测试

- 暂停：run 停在 `waiting_approval`、检查点非空、审批记录含参数与 call_id、
  工具**未执行**（invocation 仍是 pending_approval）；
- 批准：工具执行成功、run 变 succeeded、模型第二轮看到工具结果、审计留痕；
- 拒绝：工具未执行、run 仍能 succeeded、模型看到的是 rejected 与拒绝原因；
- 多级：第一步批完仍是 pending、第二步批完才执行；错误角色 403；
  第二步拒绝则整条链终止；策略规则可覆盖工具默认流程；
- 超时：过期后审批 `expired`、run `failed/approval_expired`、不能再批、
  审计有 `tool.approval.expired`，已决定的审批不受影响；
- 重复决定 409、未知审批 404、viewer 无权限 403、跨租户不可见（404）；
- 流式：收到 `run.waiting_approval` 事件且 run 状态正确。

见 `backend/tests/governance/test_hitl.py` 与 `backend/tests/governance/test_approval_flows.py`。
