# MCP 写入防重与结果核验

适用于上游支持稳定业务键的可写 MCP 工具。默认仍按单次 Run 防重。启用跨 Run 防重时，在写工具的 `input_schema` 声明业务键字段，按需指定核验工具的注册名。

```json
{
  "type": "object",
  "properties": {
    "request_id": {"type": "string", "minLength": 1, "maxLength": 200},
    "title": {"type": "string"}
  },
  "required": ["request_id", "title"],
  "x-prism-idempotency-key": "request_id",
  "x-prism-status-tool": "tickets.lookup"
}
```

业务系统应为每次新操作生成唯一的非敏感标识，重试时沿用同一个值。业务键按租户、Agent、会话、用户、凭据和工具隔离。参数或目标配置发生变化时，同一键会触发冲突。凭据存在期间不会自动过期。旧 Run 的历史操作不会补建跨 Run 凭据。

核验工具必须在同一个 MCP 服务及连接器上，声明为只读，无审批要求，且在本次可用工具和授权范围内。它接收单个字段，例如 `{"request_id":"order-17"}`。当写入超时或连接中断时，网关尝试一次查询。查询结果的 MCP 文本必须是 JSON 对象，例如：

```json
{"request_id":"order-17","status":"succeeded"}
```

只有业务键精确匹配且状态为 `succeeded` 时，才记录 `applied` 和 `tool.effect.confirmed` 审计事件。原始传输记录保留失败状态，调用方收到已核实生效的冲突提示，不会获得伪造的原始返回值。没有确证时，网关保留凭据并阻止重写。可在 Run 结束后通过 `/runs/{run_id}/effects` 查看待核验记录，再按业务系统的实际结果人工核验。即使人工标记为 `not_applied`，原键也不会自动放行。

应用层防重依赖持久化凭据和调用范围。切换会话或凭据、清除历史记录、绕过平台调用等情况需要上游自行实施幂等约束。已提交的远程写入不会因本地取消而撤销。
