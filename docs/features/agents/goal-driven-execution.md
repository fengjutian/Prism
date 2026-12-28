# 目标驱动执行（阶段 / 任务树 / 阶段验收 / 风险闸）

> 状态：**已实现**（默认随「独立复核」链路生效；拆不出阶段时退回原来的一次性复核路径）
> 关联：[agent-harness.md](agent-harness.md)（执行循环）、[hitl.md](../workflows/hitl.md)（风险暂停走的审批链）、
> [ai-chat-backlog.md](../planning/ai-chat-backlog.md)（backlog 编号 223 / 224 / 225 / 230 / 231 / 232）

## 1. 问题

平台原来已经有「验收标准抽取 → 独立复核 → 受限续跑」这条链路
（`services/agents/planning/continuation.py`），但它是**一次性**的：

- 标准一次性抽出、一次性核对，「前半段做到了、后半段没做」和
  「整件事都做完了」在结果里长得一样；
- 补跑几轮算合适、几轮算失控，没有能对账的口径；
- 停下时说不出「卡在哪个阶段、哪些条件没过」；
- 计划里要用某个工具，但那个工具不在本轮可用清单里——没人拦它。

backlog 的 223 / 224 / 225 / 230 / 231 要的就是这五件事。

## 2. 方案

五件事共用**同一份状态**（`ctx.data["goal_plan"]`），而不是各写一套：

| 编号 | 能力 | 落在哪 |
|---|---|---|
| 223 | 目标持续执行与验收循环 | `services/agents/planning/goal_loop.py` |
| 224 | AI 自主规划执行路径（列出工具与顺序；需额外授权先暂停） | `services/agents/planning/autonomous_plan.py` |
| 225 | 任务树递归拆解（父子子任务、依赖、汇总进度） | `services/agents/planning/task_tree.py` |
| 230 | 阶段自动验收（逐条给证据才算通过） | `services/agents/delivery/stage_acceptance.py` |
| 231 | 主动风险干预（权限漂移 / 需授权 / 高风险 / 预算异常） | `services/agents/tools/risk_gate.py` |

共享契约在 `services/agents/planning/goal_plan.py`。

## 3. 数据契约

```jsonc
{
  "version": 1,
  "goal": "用户这次要的原始目标",
  "stages": [                 // 230 的对象：阶段
    {
      "id": "s1",
      "title": "先把表建好",
      "criteria": ["表结构建好", "字段类型正确"],   // 可检查的通过条件
      "depends_on": [],       // 前置阶段 id
      "status": "pending|running|passed|repair|blocked|skipped",
      "attempts": 0,
      "verdict": "pass|repair|blocked|insufficient",
      "evidence": [],         // 已经拿到的证据
      "note": ""
    }
  ],
  "tree": { },                // 225 的任务树（父 → 子，深度 ≤ 4、节点 ≤ 60）
  "steps": [                  // 224 的执行路径
    {"index": 1, "tool": "…", "purpose": "…", "stage": "s1",
     "needs_authorization": false, "status": "pending"}
  ],
  "limits": {"turns": 0, "cost": 0, "seconds": 0},   // 0 = 不设限
  "repair_rounds": 0,             // 已经补跑了几轮
  "planned_tools": [],             // 做计划时的可用工具名单（权限漂移的基准）
  "attempts": 0,
  "status": "planning|executing|repair|passed|blocked"
}
```

上限在建计划时就写进去（跟平台口径一致）：

| 上限 | 取值 | 含义 |
|---|---|---|
| `turns` | `MAX_REPAIR_ROUNDS`（3） | 同一个目标最多补跑几轮 |
| `cost` | `max_tokens_per_run` | 本次运行的 token 预算 |
| `seconds` | `max_run_seconds` | 本次运行的挂钟时长（0 = 不设限） |

`turns` 记的是**补跑轮次**而不是总轮次：总轮次由 harness 的 `max_turns` 管着
（那是运行级保险丝），这里管的是「这个阶段反复没过时重跑了几次」——
那才是目标级的边界，也是「持续执行但有尽头」的落点。

**一次模型调用**同时产出阶段、执行路径与任务树（`continuation.plan_for_run`）。
拿不到可用阶段就退回原来的一次性复核路径——分阶段是**增强**，不是前提。

## 4. 阶段验收：判据是证据，不是模型的自我陈述

`stage_acceptance.decide()` 是纯函数，把「模型返回的复核结果」收口成阶段判定：

| 模型返回 | 判定 | 为什么 |
|---|---|---|
| pass + 全部条件有证据覆盖 | `pass` | 唯一的放行路径 |
| pass + 有条件没覆盖 | `repair` | 缺证据不能算通过 |
| pass + 没说覆盖了哪几条 | `insufficient` | 无从判断，不能放行 |
| repair 但说不出缺什么 | `insufficient` | 同上 |
| blocked | `blocked` | 需要人介入，后面别自己往下走 |
| 阶段没有验收条件 | `insufficient` | 没有可核对的东西 |

**证据不足就不会进入下一阶段**——这是 230 的核心承诺。

## 5. 风险闸：在执行之前停

`risk_gate.inspect()` 按四类风险检查，检查顺序是
**权限漂移 → 需额外授权 → 高风险动作 → 预算异常**：

| 风险 | 触发条件 |
|---|---|
| `permission_drift` | 计划里声明要用的工具，现在不在「本次运行的可用清单」里（执行期间权限变了） |
| `needs_authorization` | 计划里这一步被标记为需要额外授权（模型声明的，或工具根本不在可用清单里） |
| `high_risk` | 不可逆 / 对外 / 操作真实桌面的动作（`shell.exec`、`local_directory.move`、`computer.*`、`channel.*`） |
| `budget_anomaly` | 按已通过阶段的平均消耗算，剩下的预算不够跑完剩下的阶段 |

停下来走的是**既有 HITL 审批链**：建一条 `ToolApproval`、抛 `ApprovalRequired`，
运行保存检查点后挂起；批准则从检查点续跑并执行这次调用，拒绝则把「被拒绝」
回灌给模型。**现场、检查点、审计全都现成**，没有另造一套。

处置选项会一并展示（「授权这一步 / 跳过这一步 / 停止并保留现场」）。

审批记录带两样东西，缺一不可：**真实参数**与 **`call_id`**。
审批通过后平台用这条记录里的参数**重放**这次工具调用（存脱敏值会让工具
按脱敏后的参数执行），续跑则靠 `call_id` 精确匹配检查点里那条待执行的调用
（漏了它，这次调用要么被重复执行、要么结果回灌错位）。

`invocation_id` 留空是对的：风险闸在**网关派发之前**就拦下了，
这时还不存在调用记录，没有可复用的。

风险闸在**策略评估之前**触发。实际影响很小：模型只能看见策略放行的工具
（`available_tool_specs` 已经过滤过），所以它调得出来的工具基本都过得了策略；
真被策略拦下的，闸门只是让用户多点一次。

### 5.1 闸门只在分阶段模式下生效

**没有阶段就不拦。** 一次性运行（拆不出阶段）里闸门完全不介入。

理由不是「省事」，是误伤代价不对称：

- 分阶段模式下闸门有依据——「这一步是不是这个阶段该做的」「计划里有没有授权」；
- 一次性模式下这两问都答不上来，闸门只能凭「工具看起来危险」就拦；
- 而误伤的代价是把本来能跑完的交付卡成 `waiting_approval`。

第一版就是踩了这个坑：闸门对**所有**运行生效，把平台的自动验收
（跑测试脚本 `workspace.run_script`）和恢复流程里的文件搬移
（`local_directory.move`）判成高风险，于是两个既有用例直接变红。
现在闸门只在有阶段时生效，这两个用例的行为与改动前逐字节一致。

### 5.2 两档预算，只判外推那一档

平台自己已经是硬保险丝：`max_tokens_per_run` 超了直接停（`budget_exhausted`）。
闸门**不再重复拦**「快到 90% 了」——那会把本来能跑完的运行卡成待审批。

闸门只判**外推**：按已通过阶段的平均消耗算，剩下这些阶段根本跑不完。
这时候该由人决定「缩小范围」还是「停」，这才是风险闸该管的事。

「已花多少」按**真实用量**算（模型报了真实 token 就用真实值），
不用估算值——估算值把「这一轮要发的提示词」也算进去了，拿它当「已花」
会得出「刚开工就快超预算」的结论。

### 5.3 跑脚本不算高风险

`workspace.run_script` / `workspace.managed_run` 在托管工作区或沙箱里跑，
有边界（工作区内、沙箱内、无网），而且平台的自动验收就靠它们跑测试与构建。
把它们拦下来等于把交付流程全变成人工确认，所以归到「执行」类，不拦。

被拦的是「不可逆」（`shell.exec`、`local_directory.move`）、
「对外」（`channel.*`）和「操作真实桌面」（`computer.*`）。

## 6. 保留现场

计划有两个去处，分工明确：

- **事件流**（现场）：每次变更都以 `task.goal_plan` 事件写进运行事件流
  （`RunEvent.payload` 是 JSON 列）。进程重启、审批续跑之后可以从事件流里
  读回最后一份计划。它回答的是「这一步当时发生了什么」；
- **计划表**（锚点）：`goal_plans` 表另存一份最新计划，跨会话交接靠它
  （见 §6.2）。它回答的是「这个目标现在到哪了」。

停止时一定有话说清楚（`goal_loop.stop_notice`）：卡在哪个阶段、
为什么停、可以怎么办。

## 6.1 可见面：计划要能被看见

只写事件流等于「有现场但看不见」——用户打开会话只能看到最终回答，
看不到这次运行被拆成了几个阶段、哪一步没过、任务树长什么样。
所以聊天侧边面板加了「执行计划」页（`PlanBoard`）。

它**不新增接口**：数据来自已有的
`GET /api/v1/run-logs?event_type=task.goal_plan`——那个接口本来就带
会话可见性过滤（ABAC），所以「谁能看到计划」和「谁能看到这次运行」
是同一套权限，不会出现「界面显示了但用户没权限看」的裂缝。

读法有两条约定，值得记下来：

- 取**最后一条**事件就是最新计划（接口按 `created_at desc, seq desc` 排序，
  同一批写入的 `created_at` 相同，由 `seq` 兜底）；
- 计划负载是模型生成的、又被多轮推进改写过，**不能假设它长得对**：
  解析在 `planState.ts` 里做收口（字段缺失、类型不对、阶段不是列表、
  任务树带环或被截断），解析不出来就显示「本次运行没有分阶段计划」，
  而不是白屏。

面板展示的东西：整体状态、已通过阶段数、每个阶段的状态与验收结论
（`pass` / `insufficient` / `blocked`）、验收证据、阶段依赖、任务树
（带截断与结构错误的提示）。

> 已知边界：计划**只在本次运行的事件流里**时，跨会话查不到旧计划；
> 现在计划同时落在 `goal_plans` 表里，跨会话交接见 §6.2。

## 6.2 跨会话交接：同一个目标换个会话接着做

backlog 232：「新会话继承目标、已确认成果、未完成步骤和限制，避免重复写入。」

事件流解决不了——它只属于那一次 run，新会话连旧 run 的事件都读不到。
所以 `goal_plans` 表承担这个角色：

| 列 | 作用 |
|---|---|
| `plan_id` | 计划的**稳定身份**（相当于「一次持续任务的线程 id」）。审批续跑、跨会话交接都换 run，但计划是同一条，靠它认领。 |
| `conversation_id` | 当前归属的会话；交接后指向新会话。 |
| `origin_conversation_id` | 最初产生这份计划的会话，交接后也不变（要能追溯「这个目标从哪来」）。 |
| `handoff_from` / `handoffs` | 上一次交接的来源会话与交接次数。 |
| `plan` / `status` / `stage_total` / `stage_passed` | 计划本体与进度（列表页不用反序列化整份计划就能显示「过了几个阶段」）。 |

**怎么交接**：`POST /api/v1/goal-plans/{plan_id}/handoff`，body 是目标
`conversation_id`。接口返回**交接包**：目标、已确认成果（带证据）、
没做完的阶段、任务树里没做完的节点、执行上限、下一步该做哪个阶段；
计划的归属同时切到目标会话。

**新会话怎么接**：运行开始时（`goal_loop.resume_for_run`），如果当前会话
绑着一份还没做完的计划，就把它接回来——**保留阶段状态与证据**，只重置运行内的
计时与补跑轮次（「已经确认的成果」不能因为换了个会话就重新算一遍）。
交接资料挂在**用户消息**上而不是 system prompt 里：它是数据，不是指令。

**权限**：计划属于某个会话，所以「能读到会话」才谈得上「能读到计划」——
列表按 ABAC 的会话可见性过滤，详情与交接同样校验。交接要求
`write:agents`（它等于把「接着做」放到那个会话里去）。

> 已知边界：
>
> - 一份计划同时只属于**一个**会话。交接是**移交**不是复制——交出去之后，
>   原会话就查不到这份计划了。
> - 会话里有一份没做完的计划时，**该会话的新消息会接着这份计划走**。
>   想换个话题就开新会话——这是「一个会话 = 一条持续任务」的取舍。
> - 表里只留最新一份计划，历史仍在事件流里。

## 7. 边界（明确不做）

- **不做无限续跑**：补跑轮次 / 费用 / 时长上限都接平台配置，撞了就硬停；
- **不做无限拆解**：阶段 ≤ 8、任务树深度 ≤ 4 / 节点 ≤ 60、单个阶段条件 ≤ 12；
- **不把模型的自述当证据**：草稿里写「已完成」而工具记录里没有对应调用，
  阶段就判成 repair 或 insufficient；
- **不做「模型说通过就通过」**：模型不报覆盖情况时一律判 insufficient；
- **不在一次性运行里乱拦**：没有阶段就没有闸门（见 §5.1）——
  宁可少拦，不可误伤既有流程。

## 8. 实现位置

| 关注点 | 位置 |
|---|---|
| 共享契约（阶段 / 上限 / 状态 / 事件流） | `backend/app/services/agents/planning/goal_plan.py` |
| 计划落表与跨会话交接 | `backend/app/services/agents/planning/goal_plans.py` |
| 计划表（ORM / 迁移） | `backend/app/models/entities.py`（`GoalPlan`）、`backend/alembic/versions/5e6f7a8b9c0d_add_goal_plans.py` |
| 计划查询与交接接口 | `backend/app/api/v1/execution/goal_plans.py` |
| 持续执行循环 | `backend/app/services/agents/planning/goal_loop.py` |
| 阶段验收 | `backend/app/services/agents/delivery/stage_acceptance.py` |
| 风险闸 | `backend/app/services/agents/tools/risk_gate.py` |
| 任务树 | `backend/app/services/agents/planning/task_tree.py` |
| 执行路径 | `backend/app/services/agents/planning/autonomous_plan.py` |
| 模型 JSON 评估（阶段验收与独立复核共用） | `backend/app/services/agents/models/model_eval.py` |
| 接线 | `backend/app/services/agents/planning/continuation.py`、`agent_harness.py` |
| 计划可见面（面板 / 解析） | `frontend/src/features/chat/tasks/PlanBoard.tsx`、`planState.ts` |
| 测试 | `backend/tests/agents/test_goal_plan.py`、`test_stage_acceptance.py`、`test_risk_gate.py`、`test_goal_loop.py`、`test_goal_plans.py`、`backend/tests/execution/test_runs.py`、`test_goal_plans_api.py`、`frontend/src/features/chat/tasks/PlanBoard.test.tsx` |

## 9. 验收

- `tests/agents/test_goal_plan.py`：阶段解析（畸形输入 / 环 / 悬空依赖 / 截断）、
  就绪判断、状态流转、上限计算、事件流往返；
- `tests/agents/test_stage_acceptance.py`：`decide()` 的每一条分支，
  特别是「模型说通过但没证据」必须判成 repair / insufficient；
- `tests/agents/test_risk_gate.py`：四类风险的触发与不触发、处置选项、
  审批记录带真实参数与 `call_id`，以及**「一次性运行不拦任何工具」这条边界**；
- `tests/agents/test_goal_loop.py`：通过 → 推进、没通过 → 再补一轮、
  连续两轮没证据 → 停、补跑轮次撞上限 → 停。
- `tests/agents/test_goal_plans.py`：计划落表（一条记录认领同一份计划）、
  交接包分得清已确认成果与未完成步骤、交接后归属切换、**恢复时保留已确认的成果**；
- `tests/execution/test_goal_plans_api.py`：列表 / 详情 / 交接，
  以及三条权限边界（只读角色不能交接、别的租户看不见、目标会话不存在报 404）。

回归护栏（这三个用例在第一版闸门设计下会红，是这次改设计的直接原因）：
`tests/agents/test_delivery_checks.py::test_autocheck_gateway`（自动验收跑测试脚本）、
`tests/agents/test_delivery_limits.py::test_budget_resume`（预算耗尽要报
`budget_exhausted`，不是待审批）、`tests/conversations/test_streaming_api.py`
（恢复流程里的文件搬移）。
