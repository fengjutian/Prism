# 本地 API 测试

在工具中心选择 Agent 和「本地 API 测试」工具包。12 个工具沿用目录隔离和逐项授权。工具只向本 Agent 启动的 Mock 服务发送 HTTP 请求，无法指定外部 URL、端口、重定向或请求头。测试通过表示示例与断言一致，不能证明实际业务后端正确。

## 快速验证

在授权目录准备 `examples.json`。也可以使用原有 `api.mock` 导出的 JSON 或 OpenAPI 3 JSON。

```json
{
  "GET /users/{id} 200 application/json": {"items":[{"name":"Ada"}]},
  "GET /users/{id} 404 application/json": {"error":"not found"},
  "POST /users 201 application/json": {"created":true}
}
```

把以下内容保存为同目录的 `cases.json`。也可使用 `api.test_template` 先生成模板，另存到项目目录后补充断言。

```json
[
  {"method":"GET","route":"/users/7","expected_status":200,"pointer":"/items/0/name","expected":"Ada"},
  {"method":"GET","route":"/users/7","response_status":404,"expected_status":404,"pointer":"/error","expected":"not found"},
  {"method":"POST","route":"/users","body":{"name":"Ada"},"expected_status":201,"pointer":"/created","expected":true}
]
```

一次性运行时，调用 `api.test_report` 并传入 `{"path":"examples.json","cases":"cases.json"}`。工具启动临时 HTTP 服务、执行三次请求、关闭监听，再把 JSON 报告保存到产物中心。报告包含通过数、失败数、每条用例的耗时和断言结果。

交互测试时，先执行 `api.mock_start`，把返回的 service_id 用于后续请求。完成后调用 `api.mock_stop`。例如可直接在 Agent 对话中输入以下任务。

> 用 examples.json 启动 Mock，执行 cases.json，列出失败用例及原因，最后停止服务。

## 工具清单

| 名称 | 作用 | 必填参数 | 目录权限 |
|---|---|---|---|
| `api.mock_start` | 从 OpenAPI 或响应示例启动本机 Mock 服务 | path | 编辑 |
| `api.mock_status` | 查看当前 Agent 的 Mock 服务状态与剩余时间 | 无 | 读取 |
| `api.mock_stop` | 停止指定本机 Mock 服务并释放端口 | service_id | 编辑 |
| `api.mock_history` | 查看近期请求方法、匹配模板和状态，不记录正文 | service_id | 读取 |
| `api.mock_routes` | 预览可用模拟路由和状态码 | path | 读取 |
| `api.request` | 向本 Agent 的 Mock 服务发送 HTTP 请求并读取 JSON | service_id method route | 读取 |
| `api.assert_response` | 检查模拟响应状态及指定 JSON Pointer 的值 | service_id method route expected_status pointer expected | 读取 |
| `api.test_suite` | 批量执行本地接口测试并汇总断言结果 | service_id cases | 读取 |
| `api.test_report` | 根据本地示例和用例生成独立 HTTP 测试报告 | path cases | 编辑 |
| `api.example_gaps` | 列出 OpenAPI 缺失 JSON 示例的响应 | path | 读取 |
| `api.example_check` | 按 OpenAPI 响应模型校验内嵌 JSON 示例 | path | 读取 |
| `api.test_template` | 从 OpenAPI 或示例生成可编辑的测试用例文件 | path | 编辑 |

## 路由与断言

- 支持 GET、POST、PUT、PATCH、DELETE。动态参数占一个完整路径段，静态路径优先。工具调用使用以 / 开头的 ASCII 路径，不支持查询串、百分号转义和上级路径。为便于离线复用，模板把所有动态值替换为 1，最多生成 30 行，请按需修改。
- 默认选取匹配路由的最小状态码，可通过 response_status 选择其他已配置示例。expected_status 独立用于校验。未命中路由或未配置该响应时，matched 为 false，即使预期为 404 也不会通过。body 为可选 JSON 对象，不参与路由选择或数据持久化。
- pointer 按 JSON Pointer 定位值，空字符串表示整个文档，~1 代表斜杠，~0 代表波浪号。expected 使用 JSON 值，区分布尔值和数字。批量用例允许仅断言状态，pointer 与 expected 必须同时提供或同时省略。
- OpenAPI 只读直接声明的 application/json 响应，优先 example，其次取 examples 中第一个含 value 的样本。跳过无内容状态、范围状态码和缺少示例的响应。仅处理本地 components/schemas 引用，支持基础类型、必填、枚举、数值和长度范围、数组及对象。格式注解不强制校验，不支持的约束会标记 unsupported_schema。不会请求外部引用。

## 运行限制

- 仅监听 127.0.0.1 随机端口，服务默认 5 分钟自动结束。每个后端进程最多 12 个实例，每个 Agent 同时保留一个交互服务，服务不跨进程或重启恢复。停止或切换工作目录后，原服务 ID 不能用于新目录。
- 启动返回的 base_url 包含随机访问路径。持有地址的本机进程可以访问样本。仅使用脱敏数据，避免分享链接。服务端每次请求复核目录快照。重新授权 Agent 前请主动停止服务。最近 80 条请求历史只存方法、模板、状态和匹配结果，工具调用参数与产物仍受平台审计规则管理。
- 每个输入 JSON 文件最大 2 MiB，最多 200 项响应，单条响应或请求正文最大 64 KiB，每份测试文件 1 到 30 个用例。平台还可能限制返回体积。
