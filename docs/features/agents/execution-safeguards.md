# Agent 执行前评估与故障处理

以下接口均以 `/api/v1` 为前缀。

## AG-033 执行前模拟

向 `POST /agents/{agent_id}/simulate` 提交计划，例如

```json
{"task":"汇总订单","tools":["export"],"model_calls":3,"output_tokens_per_call":512,"tool_tokens_per_call":256,"token_budget":8000,"cost_budget_micros":50000}
```

模拟按 Agent 当前模型和配置价格，累计估算每轮输入与输出。金额以返回币种的百万分之一计。未配置价格时金额为 null。结果不包括第三方工具费用、重试或实际检索内容。模拟不会创建运行或调用工具。blockers 只用于预判，正式执行时仍须鉴权。

## AG-034 管理员接管

1. 确认目标主机连接同一数据库，具备运行所需的模型、工具和共享资源。先停止或隔离源主机，确保其不能继续写入或调用外部服务。检查未确认的外部操作，避免重复执行。
2. 由拥有运行的管理员调用 `GET /runs/{run_id}/replay` 获取 checkpoint_host 和 checkpoint_revision。仅适用于有安全断点、允许无人值守、仍在运行的非私密顶层任务。
3. 在目标主机调用 `POST /conversations/{conversation_id}/runs/{run_id}/takeover`，传入 host、revision 和布尔值 source_isolated。只有完成隔离后才可传 true。该字段是人工确认，服务不会自动隔离主机。
4. 断点过期或已被领取时重新查验运行状态。请求超时也应先查回放，检查 run.remote_takeover 事件。不要盲目重试。

### 外部隔离完成后自动接管

默认关闭。目标主机可把环境变量 `PRISM_ISOLATION_RECEIPTS` 指向由可信运维系统独占写入、应用只读挂载的绝对目录。禁止使用用户工作区、产物目录或工具可写目录。回执具有接管授权效力，应用不验证数字签名。集群内每台主机应具有唯一且稳定的主机名。

运维系统确认源主机已经停止执行且不能恢复旧进程后，使用原子重命名发布 `<revision>.json`，例如

```json
{"tenant_id":"default","run_id":"run_example","host":"worker-01","revision":"0123456789abcdef0123456789abcdef","source_isolated":true}
```

每份回执限一个断点，最大 4096 字节。后台恢复循环复核回执和原始身份权限，再通过数据库条件更新竞争执行权。回执失配时不接管。恢复后应清除回执。主机失联、心跳中断都不能单独证明隔离完成。应用不负责检测主机故障、断电或阻断旧进程。

## AG-035 本地文件补偿

读取 `GET /conversations/{conversation_id}/controls`，保留其他设置，将 rollback_files_on_failure 设为 true 后通过同路径 PUT 保存。默认关闭。仅在顶层运行失败且没有可恢复断点时尝试补偿。需要原身份有写权限、目录授权仍有效且文件内容符合检查点。发生冲突时保留用户修改，可检查 run.file_checkpoint.compensate 审计和文件检查点。文件系统与数据库不具备跨系统原子性，进程崩溃后应人工核对。邮件、支付等外部服务操作不在补偿范围内。

### 失败后续偿

待补偿状态与失败记录一起保存到运行的 `chat_controls._file_compensation`。若即时补偿中断，同主机后台恢复循环在首次到期（30 秒）后最多再尝试 3 次，后续间隔为 60 秒和 120 秒，每次重建原身份并复核权限。重试前持久化计数，因此进程中断也会消耗一次机会。每次扫描最多处理 10 条记录。

- `pending` 等待重试，需保持原目录挂载和主机名。
- `completed` 已恢复，`skipped` 无需恢复。
- `blocked` 预检或恢复失败，需人工检查内容与授权。
- `exhausted` 已用完重试额度。检查最后一次尝试及文件状态，必要时使用人工回滚接口。

## AG-036 多 Agent 文件交接

批量任务返回 file_versions，按文件名和 SHA-256 列出已验收产物及来源。同名多摘要会标记 conflict。消费者在 dependency_files 中声明文件名，可用 dependency_versions 字典将文件名绑定到已知的 64 位小写十六进制摘要。匹配不到唯一来源时拒绝交接，可缩小 depends_on 范围。读取时仍校验权限、大小与实际内容。版本目录引用原产物，不额外保存文件副本。
