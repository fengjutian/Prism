# Agent 工具绑定与授权

## 绑定上限

在后端环境变量或 `backend/.env` 设置 `AGENT_TOOL_BINDING_LIMIT=500`。默认 500，取值为正整数。重启后端后生效。此值限制一个 Agent 持久化的不同工具名数量，与模型每轮工具上下文预算相互独立。

专家模板读取全部非空工具名，按首次出现的顺序去重。实例化模板、修改绑定、创建或应用工具目录、授权并绑定时检查总数。超过上限的请求返回 HTTP 422，错误详情包含 `count` 和 `limit`，不会只保存前一部分。授权面板的接口每次最多接收 500 个名称，跨请求的批次分别提交。

更新配置不会自动扩展已有 Agent 的权限，也不会删除现有绑定。旧模板曾被截断时，先将模板的 `bundled_tools` 与 Agent 的 `tool_names` 做差异比较，保留手工调整，按需同步缺失项。

## 判断工具能否执行

- `all_allowed` 按平台策略和执行环境筛选。显式 `allowlist` 只允许列出的工具，空列表不提供工具。`none` 关闭全部工具。
- `GET /api/v1/agents/{agent_id}/tools` 中，`allowed` 表示策略放行，`bound` 表示绑定范围包含该工具，`available` 表示通过静态检查。`blocking_reasons` 保留多个阻断原因，`error_code` 给出首要原因。
- `GET /api/v1/agents/{agent_id}/capability-readiness` 返回 Agent 范围内的能力摘要。存在异常时，`tool_issues` 按工具名返回原因。可用但需审批的工具列入 `approval_tools`。没有对应条目时可省略这两个字段。
- 执行网关重新检查策略、绑定和依赖。任务范围、工作区、模型本轮清单、参数校验、审批和凭据检查仍然生效。通过静态检查不保证本次执行必然成功。

| 错误码 | 处理方式 |
| --- | --- |
| `tool_not_found` | 检查注册表和工具名称 |
| `tool_disabled` | 检查启用状态或只读模式 |
| `tool_not_bound` | 检查 Agent 的工具范围及绑定清单 |
| `policy_denied` | 查阅匹配的策略、资源权限及审计原因 |
| `dependency_missing` | 查看 `missing_dependencies`，安装依赖或调整运行环境 |
| `tool_not_offered` | 检查当前轮次实际提供的工具和任务范围 |
| `tool_arguments_invalid` | 按工具参数定义修正输入 |
| `secret_forbidden` | 检查凭据配置与授权，避免在提示词中填写明文 |
| `tool_timeout` | 核对执行记录后再判断是否重试 |
| `tool_execution_failed` | 检查具体执行错误与输入文件 |
