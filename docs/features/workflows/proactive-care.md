# 主动关怀（规则驱动 P0）

主动关怀把“能定时推送”扩展为一条可治理的决策链：业务模块提交结构化事件，
启用的策略按事件类型和等值条件判断是否需要联系外部用户，再经过静默时段、
最小间隔、每日上限和时间窗去重。每次命中或抑制都生成可解释的 Decision。

## 安全边界

- 策略默认停用，创建后必须显式启用。
- 默认 `delivery_mode=review`，命中只产生待复核任务，不会自动外发。
- 只有管理员显式选择 `auto` 才会直接调用已配置的渠道。
- P0 不执行脚本或任意表达式，也不让模型决定是否发送；条件仅支持等值和集合匹配。
- 事件 payload 应只包含结构化、非敏感摘要；审计不记录消息正文。
- 策略、事件和 Decision 都受 ORM 租户过滤保护。

## 决策状态

`pending` 等待人工复核；`approved` 已允许发送；`sending` 正在投递；`sent` 已发送；
`suppressed` 被静默期、频控、每日上限或模板校验抑制；`cancelled` 已人工撤销；
`failed` 投递失败，可在排除渠道故障后重试。

反馈支持 `helpful`、`not_helpful`、`too_frequent`、`irrelevant`，作为后续调规则的
显式信号，不自动改变生产策略。

## API

- `POST /api/v1/proactive/policies`：创建策略。
- `GET /api/v1/proactive/policies`：列出当前租户策略。
- `PATCH /api/v1/proactive/policies/{id}/enabled`：启停策略。
- `POST /api/v1/proactive/events/evaluate`：提交事件并立即评估。
- `GET /api/v1/proactive/decisions`：查看解释与状态。
- `POST /api/v1/proactive/decisions/{id}/send`：人工确认并发送。
- `POST /api/v1/proactive/decisions/{id}/cancel`：发送前撤销。
- `POST /api/v1/proactive/decisions/{id}/feedback`：记录效果反馈。

后台 maintenance worker 每 5 秒消费一次其它模块通过 `emit_event` 写入的排队事件。
这使记忆、运行状态、监控或业务连接器可以提交事件，而不必直接依赖渠道实现。
