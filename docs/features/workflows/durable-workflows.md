# 持久化工作流（进程内 / Temporal 适配层）

<!-- acceptance: durable-workflows-temporal status: implemented_pending_env -->
验收状态：**待真实 Temporal 服务验证**（[验收证据](../../acceptance/evidence/durable-workflows-temporal.md)）

> 对标对象：Octop / 企业版的「持久化工作流调度」（V0.4 Enterprise）
> 状态：**进程内后端已实现并验证**；**Temporal 适配层已实现，但未在真实 Temporal 服务上验证**
> 目标版本：V0.4

## 1. 问题

一次运行发生在 HTTP 请求里：进程重启、滚动发布、机器挂掉，这次运行就停在半截。
`runs` 表记录了结果，但**没有「编排状态」**——没人知道停在哪一步，重跑只能靠人。

这类问题有两条路：

1. 引入 Temporal（或同类引擎），把执行放到服务端；
2. 自己加一层**很薄的编排状态**：每一步提交，续跑从断点开始。

Temporal 的能力更完整，但它要求一个常驻服务 + 数据库，且模型/工具调用必须
改造成幂等 Activity。对一个还在演进的自托管项目，先做第 2 条更稳：
**没有外部依赖也能跑，将来换 Temporal 时业务代码不用动。**

## 2. 方案

### 2.1 三步编排，每步提交

```text
prepare ──▶ respond ──▶ finish
校验会话     调一次 AgentRuntime    写输出
```

`workflow_executions` 记录 `status / step / payload / output / error_*`。
每一步完成后 `step` 前移并提交——进程在任何位置挂掉，续跑都从这一步开始。

**它不是新的执行引擎**：会话、消息、Run、工具循环仍然是 `AgentRuntime` 的。
这层只负责「走到哪、输入是什么、输出是什么」。

### 2.2 `respond` 必须幂等

`AgentRuntime.respond` 会写用户消息、调模型、写助手消息——重复执行就是重复花钱。
所以执行创建时就固定一个 `run_id`，`respond` 执行前先查 `Run`：

| 情况 | 行为 |
|---|---|
| `Run` 不存在 | 正常执行，调用模型 |
| `Run` 已成功 | 从会话里取回那次回复，**不再调模型** |
| `Run` 存在但没成功 | 标记 `workflow_interrupted` 并失败，**不自动重跑** |

第三条是刻意的：半截运行可能已经产生了消息、token 消耗甚至工具副作用。
**宁可停下来，也不猜。**

### 2.3 两个后端，同一份执行记录

| 后端 | 谁在推进 | 恢复方式 |
|---|---|---|
| `inprocess`（默认） | 当前进程循环调用 `advance()` | 进程挂了需人工 `resume` |
| `temporal` | Temporal Activity 调 `advance()` | 服务端自动续跑 |

`advance(execution_id)` 是唯一入口：执行下一步、提交、返回 `{status, step}`。
工作流代码不认识 Temporal——换后端不碰业务逻辑。

Temporal 侧（`workflows/temporal_worker.py`）：

```text
AgentRunWorkflow(execution_id)
  loop:
    result = await execute_activity(advance_workflow_step, execution_id)
    if result.status in (succeeded, failed): break
```

### 2.4 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/workflows/agent-runs` | body `{conversation_id, content}`，返回 202 + 执行记录 |
| GET | `/workflows/{id}` | 状态 / step / output / error |
| POST | `/workflows/{id}/resume` | 续跑 pending / running（失败的不自动重试，409） |

写操作要 `write:agents`；`workflow.started` / `workflow.resumed` 写审计。

### 2.5 启用 Temporal

```bash
pip install temporalio
temporal server start-dev              # 本地：gRPC 7233，Web UI 8233

export WORKFLOW_BACKEND=temporal
export TEMPORAL_HOST=localhost:7233
export TEMPORAL_NAMESPACE=default
export TEMPORAL_TASK_QUEUE=agent-platform

python -m app.workflows.temporal_worker   # 另起一个 worker 进程
```

没装 `temporalio` 或连不上服务时，**不会让应用起不来**：后台启动失败会写回
执行记录（`backend_unavailable`），调用方能在 `GET /workflows/{id}` 看到原因。

## 3. 边界（不做什么）

- **不迁移 cron**。`cron_scheduler` 仍是进程内循环；多副本下的重复触发问题要等
  真实调度后端。
- **不迁移流式输出**。工作流接口只有最终结果；SSE 仍走 `/messages/stream`。
- **不做 DAG / 并行分支**。当前只有线性三步。
- **不保证「respond」细粒度重试**。一次模型调用 + 工具循环在一个 Activity 里；
  重试会重新进入这一步，靠幂等检查兜底，而不是把每次模型调用拆成 Activity。
- **不做失败自动重试**。失败要人决定，理由见 §2.2。
- **Temporal 路径未在真实服务上验证**。本机没有 Temporal；代码按官方 SDK 形态写，
  但端到端行为（worker 注册、重试、恢复）需要在部署环境验证后才算数。

## 4. 验证

`backend/tests/workflows/test_workflows.py`（10 条，全部基于进程内后端）：

- 正常路径：执行 → succeeded、step=3、output 有 run_id 与 answer、会话里两条消息；
- 未知会话 404、viewer 403、跨租户 404；
- **模拟崩溃后续跑不重复调模型**：把执行改回 `running/step=1` 再 resume，
  模型调用次数不变、消息不重复；
- **半截运行不重放**：`Run` 存在但失败 → `workflow_interrupted`；
- 步骤抛异常 → `workflow_error`，且 resume 返回 409；
- 已完成的执行 resume 幂等（200，succeeded）；
- 未知 `WORKFLOW_BACKEND` → 503；Temporal 未装/连不上 → 执行记录
  `backend_unavailable`。

## 5. 后续

- 真实 Temporal 服务上跑一遍 worker + 重试 + 恢复，再把这节改成「已验证」；
- 把 `cron` 与「团队协作运行」作为第二、三种 `kind` 接入同一张执行表；
- Activity 粒度细化到「一次模型调用」，才谈得上真正的细粒度重试。
