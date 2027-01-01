# 按工具调用次数配额

<!-- acceptance: tool-call-quota status: implemented -->
验收状态：**按工具调用次数配额已落地**（[验收证据](../../acceptance/evidence/tool-call-quota.md)）

> 状态：已实现。对标清单里「按工具调用配额」那一项。
> 相关代码：`services/governance/tool_quota.py`、`services/tooling/core/gateway.py`、
> `api/v1/integrations/gateway.py`。

## 1. 问题

已有的两类配额都管不到「工具被调了多少次」：

- 每分钟请求数限流按 HTTP 入口计，看不见 Agent 内部一次运行里的连续工具调用；
- 每日运行数与 token 配额按运行/模型请求计，一个只读工具的 Agent 可以把
  `knowledge_search` 或执行器调到饱和，而运行数只加一。

## 2. 根因

配额口径与资源消耗的单位不一致。工具调用的单位是「次」，且它发生在
Agent Loop 内部，不经过 HTTP 入口，所以必须**在工具网关里、执行之前**拦。

## 3. 方案

### 3.1 数据模型

| 表 | 作用 |
|---|---|
| `tool_quota_limits` | 上限配置：作用域 + 工具名 + 窗口 + 次数 |
| `tool_quota_usages` | 每个窗口的实时用量（`consumed_calls`） |
| `tool_quota_charges` | 每次调用的扣费凭证，`(invocation_id, usage_id)` 唯一 |

作用域回退顺序与 token 配额一致：`key → user → agent → tenant → global`，先命中先用。
同一作用域内先看通配规则 `tool_name="*"`，再用具体工具名覆盖同窗口的规则。

窗口支持 `hour` / `day` / `month`，**多个窗口各自独立生效**：
可以同时配「每小时最多 10 次」和「每天最多 100 次」。

### 3.2 原子扣减与幂等

扣减是一条带条件的 UPDATE：

```sql
UPDATE tool_quota_usages
   SET consumed_calls = consumed_calls + 1
 WHERE id = :id
   AND consumed_calls + 1 <= :limit
```

受影响行数为 0 即超限，两个并发调用不会都读到「还有一次」。

一个调用可能同时受小时窗与天窗约束，所以会扣多行；中途某行失败时，
把已经扣掉的行补回去再抛 429，避免失败请求白占额度。

HITL 审批通过后的重放会复用同一个 `invocation_id`，`tool_quota_charges`
的唯一约束保证**一次逻辑调用只扣一次**。策略拒绝、参数校验失败的调用
不会走到扣费这一步——它们没有执行，不该计数。

### 3.3 拒绝的表现

配额超限在工具网关内部表现为一次 `denied` 决策：

```json
{
  "status": "denied",
  "allowed": false,
  "error_code": "quota_exceeded",
  "error_message": "工具调用配额已用尽：python 在 day 窗口最多 20 次"
}
```

这样 Agent Loop 与直接调用接口看到的是同一种「工具不可用」语义，
模型会收到错误并停止重试；不是 HTTP 500，也不是半截执行。

### 3.4 配置

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `TOOL_QUOTA_ENABLED` | `true` | 总开关 |
| `TOOL_QUOTA_KEY_DAILY_CALLS` | `0` | 数据库没有限额时的默认值，0 = 不限 |
| `TOOL_QUOTA_AGENT_DAILY_CALLS` | `0` | 同上 |
| `TOOL_QUOTA_TENANT_DAILY_CALLS` | `0` | 同上 |
| `TOOL_QUOTA_GLOBAL_DAILY_CALLS` | `0` | 同上 |

### 3.5 管理接口

| 方法 | 路径 | 权限 |
|---|---|---|
| GET | `/api/v1/gateway/tool-quota/limits` | `write:tools` |
| POST | `/api/v1/gateway/tool-quota/limits` | `write:tools` |
| DELETE | `/api/v1/gateway/tool-quota/limits/{id}` | `write:tools` |
| GET | `/api/v1/gateway/tool-quota?tool_name=...` | `write:tools` |

POST 是 upsert：唯一键 `(scope_type, scope_id, tool_name, window_kind)`，
重复提交是覆盖，不是叠加。

## 4. 边界（明确不做）

- **不与金额挂钩**。工具配额只数次数，不估算每次调用的成本。
- **不做按团队/按会话的配额**。作用域只有 key / user / agent / tenant / global。
- **不做配额预警/通知**。只有超限拒绝，没有「用到 80% 提醒」。
- **不做跨副本共享的实时账**。用量在数据库里，天然多副本可见；但没有内存缓存，
  每次调用多一次 UPDATE，量级与工具调用本身相比可忽略。
- **不按工具成功/失败区分**。调用发生了就计数；失败也要计，否则可以用失败重试刷次数。

## 5. 验证

`backend/tests/governance/test_tool_quota.py` 覆盖：第二次调用被拒、具体工具覆盖通配、
agent 作用域优先于 global、小时窗与天窗独立、状态接口、限额 CRUD、
策略拒绝不消耗额度。
