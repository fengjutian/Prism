# 模型网关与成本治理

在后端环境配置 MODEL_GOVERNANCE 并重启全部副本。未匹配策略的租户保持原网关行为。该配置只适用于经过 Gateway.stream 的调用。实际租户 ID 优先匹配，未命中时使用 * 的完整策略，两者不合并。

以下示例假设已有 MODEL_PROVIDERS 和 MODEL_ROUTES，逻辑模型 chat 的两个候选为 a 的 large 和 b 的 small。分数和价格仅用于演示。Redis 地址应替换为部署环境中启用持久化、禁止逐出预算数据的独立实例或数据库。

```dotenv
REDIS_URL=redis://localhost:6379/0
MODEL_PRICE_CURRENCY=USD
MODEL_PRICES='{"a:large":{"input":10,"output":20},"b:small":{"input":1,"output":2}}'
MODEL_GOVERNANCE='{"default":{"strategy":"cost","daily_tokens":1000000,"daily_cost_micros":10000000,"departments":{"user:u":"design","agent:agent-id":"support"},"quality":{"a:large":98,"b:small":80},"alert_cost_micros":50000,"min_samples":10,"spike_multiple":3.0}}'
```

## 准入与切换

- ordered 保留原顺序。cost 优先选择预计总价低的候选，同价按质量分降序。quality 按质量分降序，同分按预计总价升序。质量分由运维人员配置，建议使用同一评测集的分数。未评分的候选排在有分数的候选之后，缺价按无限大处理。
- 单价以每百万 token 计。精确的 provider:model 单价优先，其次按实际模型名称匹配现有 MODEL_PRICES 价格表，包括默认价。金额以币种的百万分之一计，示例日限额为 10 美元。不同副本应使用相同策略、币种、价格和 Redis 数据库。
- 在原有配额和任务预算之外，再按 UTC 日独立检查租户的已用和预占总和。省略限额表示不限制，0 表示零额度。每次上游尝试按预估输入和输出上限预占，超过预算或金额受限时价格未知会跳过该候选。所有候选都被预算拒绝时返回 429。账本不可用时拒绝准入并返回 503。
- 保留现有能力过滤、熔断和重试规则。首段输出前可按现有规则切换供应商，超时依照原策略直接返回。首段输出后禁止换源。无输出的失败尝试释放预占。输出后中断或缺少用量时按预占结算。供应商实际收费可能包含未返回用量的失败请求。
- 并发通过 Redis WATCH 和 MULTI 控制，同一预占凭证只扣一次。实际用量高于估算时如实计入，后续请求按新余额检查。预算限制请求准入，无法强制已发出的请求停止计费。

## 报表和告警

在 backend 目录由可信运维人员运行。省略 --day 查询 UTC 当天，--model 附带按输入和输出各 1000 token 排序的当前候选、质量分与单价。

```sh
python -m app.services.usage_reporting.model_governance default --model chat
python -m app.services.usage_reporting.model_governance default --day 2026-12-22
```

部门按 key、user、agent 的 ID 顺序匹配，未匹配记入 unallocated。每次调用只分配给一个部门。groups 按部门和真实供应商模型组合汇总，estimated 表示估算次数，unpriced 表示未计价次数。cost 为已知金额的微单位总和。历史 RunCost 仍按逻辑模型计价，两份报表不可相加。

达到单次阈值、超出预占，或同日同部门同上游的单次金额超过历史均值指定倍数且样本充足时，日志输出 gateway_cost_anomaly。分组保留告警计数和最近一次详情，可通过现有日志采集器订阅。没有直接发送邮件或消息。

Redis 每日账本自最后一次预占起保留 32 天。进程崩溃或结算故障可能留下当日预占。检查 gateway_settlement_failed 日志、held_tokens 和 held_cost，并与供应商明细核对。次日使用新的额度窗口。Redis 数据丢失会丢失这份额度状态，生产部署需要监控持久化和容量。
