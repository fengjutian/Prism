# 计费与成本口径（价格表 + RunCost + 报表金额）

> 对标对象：Octop「平台级计费与成本管理」（V0.4 Enterprise）
> 状态：**已实现**（价格表、运行级成本快照、报表金额与覆盖率、平台超管跨租户视图）
> 目标版本：V0.4

## 1. 问题

V0.3 的用量报表已经能给出 token 合计与覆盖率，但**回答不了「花了多少钱」**：

- token 是消耗量，不是金额；换算需要一张价格表；
- 报表里的 token 合计本身是**下界**（模型可能没上报 usage），
  乘以价格之后这个误差会被原样放大成「账单不准」；
- 调价之后回看历史，如果金额是实时算的，历史数字会跟着变——账目无法对账。

所以「金额」不是一个派生字段，而是一次**带时间戳的结算结果**。

## 2. 根因

上一轮只做了「计量」（token），没做「计价」。两件事的失败模式不同：

| | 计量 | 计价 |
|---|---|---|
| 数据来源 | provider 上报的 usage | 运维配置的价格表 |
| 缺失时 | token 为 None（不写 0） | 金额不可得（不是 0 元） |
| 会变吗 | 不会 | **会**（供应商调价） |

把计价塞进报表查询里，等于让「历史账单」随价格表漂移；
而把价格写死在代码里，则会在供应商调价的当天开始算错。

## 3. 方案

### 3.1 价格表由运维注入，仓库里没有价格

`MODEL_PRICES`（`backend/app/core/config.py`）是一段 JSON：

```json
{
  "gpt-4o": {"input": 2.5, "output": 10.0},
  "gpt-4o-mini": {"input": 0.15, "output": 0.6},
  "default": {"input": 1.0, "output": 3.0}
}
```

- 单位是「每 100 万 token 的价格」，币种由 `MODEL_PRICE_CURRENCY` 决定（默认 USD）；
- `default` 可选，只作为兜底；没有兜底时，未列出的模型**不计算金额**；
- 模型名支持「家族前缀」匹配：表里写 `gpt-4o-mini` 也能覆盖 `gpt-4o-mini-2024-07-18`；
- 价格表解析失败**不会让报表 500**，只是金额不可用（warning 日志里能看到原因）。

### 3.2 金额用整数微单位

`services/usage_reporting/pricing.py` 把金额表示成 **micros**（1e-6 个币种单位）的整数：

```text
cost_micros = prompt_tokens × input_per_million + completion_tokens × output_per_million
```

因为「每百万 token 的价格」乘以「token 数」恰好就是微单位，
中间不需要除以 1e6 再乘回来，也就没有浮点误差。
SQLite 与 PostgreSQL 上的整数求和结果一致——这一点对账时很重要。

### 3.3 每次运行写一条快照

`RunCost`（`run_costs` 表）在 `RunRecorder.succeed` 里写入
（`services/execution/runs.py`、`services/usage_reporting/costing.py`）：

| 字段 | 含义 |
|---|---|
| `run_id` | 一次运行一条（唯一约束） |
| `model` / `agent_id` | 计费时的模型与 Agent（改了以后也能解释这笔钱） |
| `input_price_micros` / `output_price_micros` | **当时的单价快照** |
| `prompt_tokens` / `completion_tokens` | 计费依据 |
| `input_cost_micros` / `output_cost_micros` / `total_cost_micros` | 金额 |
| `currency` | 币种 |
| `priced` | 价格表里有没有这个模型：`False` 表示**算不出来**，不是 0 元 |

三个刻意的决定：

1. **和 token 在同一次事务里写**。分开写会出现「有 token 没金额」的中间态；
2. **审批续跑时更新同一条记录**（按 `run_id` 唯一），不另起一条；
3. **失败运行不写**。半截运行的 token 可能没上报，记进去比不记更糟。

### 3.4 报表：金额必须带覆盖率

`UsageBucket` 新增 `cost_micros` / `runs_with_cost` / `cost_coverage`：

```text
cost_coverage = runs_with_cost / runs_with_usage
```

分母是**已上报 token 的运行**，不是全部运行——token 都没有的运行，
再好的价格表也算不出钱，把它算进分母只会让覆盖率无意义地变低。

金额与覆盖率必须一起给。只给金额，读的人会把它当成「本窗口真实花费」；
覆盖率不足 100% 时它只是**下限**。这个规矩与 token 口径完全一致。

### 3.5 平台超管：唯一能跨租户看账的人

`GET /api/v1/usage/platform` 返回按租户聚合的用量与金额。

- 需要 `is_platform_admin = true` **且** 角色是 admin；
- 该标记**不能通过 API 授予**——它等于「看所有租户的账单」；
  只能由引导流程（首个 bootstrap admin 自动获得）或运维直接改库；
- 实现上用 `include_all_tenants` 显式绕过 ORM 租户过滤，
  绕过行为留在代码里可见（`usage.platform_breakdown`）；
- 普通租户 admin 即使有全部权限，也只返回 403。

### 3.6 导出

XLSX 导出新增 `输入 token` / `输出 token` / `金额（币种）` / `计费覆盖率` 四列，
口径与屏幕完全一致（同一个 `_timeline`）。

## 4. 边界（不做什么）

- **不内置价格**。仓库里没有也不应该有一张会过期的价格表。
- **不做预算/告警**。配额仍是「运行次数」，金额配额要等计费稳定后再加。
- **不做多币种换算**。一张表一个币种；混币种会让求和失去意义。
- **不做按租户定价**。价格是平台级配置，租户级折扣属于商务系统。
- **不追溯重算**。调价只影响之后写入的记录；历史金额保持当时的单价快照。
- **不给 API 授予平台超管的能力**。避免「管理员给自己开跨租户视图」。
- **失败运行不计费**。

## 5. 验证

`backend/tests/usage/test_cost_accounting.py`（13 条）：

- 价格表换算（100 万输入 + 100 万输出 = 10 个币种单位）、版本后缀匹配、`default` 兜底；
- 未知模型返回 `None` 而不是 0；坏 JSON 不抛异常；
- 运行结束后 `cost_micros` / `runs_with_cost` / `cost_coverage` 正确；
- 没上报 token 的运行不产生金额，也不拉低覆盖率（分母不含它）；
- 价格表缺模型时覆盖率降到 0.5，金额只算能算的那一半；
- 时间序列按桶带金额；XLSX 有金额与覆盖率两列且数值对得上；
- 平台接口：普通 admin 403、平台超管能同时看到两个租户、总数正确、只读（POST 405）。

## 6. 运维注意

升级到本版本会自动建 `run_costs` 表，并把已存在的 `bootstrap-admin-*` 密钥
标记为平台超管（否则升级后没人能看跨租户账）。

要看到金额，至少配置一项：

```bash
MODEL_PRICES='{"gpt-4o-mini": {"input": 0.15, "output": 0.6}}'
MODEL_PRICE_CURRENCY=USD
```

没配价格表时报表不会报错，只是金额为 0 且覆盖率为 0——
这是「没配」而不是「免费」，界面上写的是「未定价」。
