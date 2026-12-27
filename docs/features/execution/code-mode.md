# Code Mode（Monty 轻量 Python 编排）

> 状态：**已实现，默认关闭**（`CODE_MODE_ENABLED=true` 打开）。
> 背景与取舍见 [monty-borrowing-analysis.md](monty-borrowing-analysis.md)。
> 当前支持：只读工具默认、可配置写工具、审批工具的挂起/恢复；重活仍走现有容器执行器。

## 1. 它解决什么

普通 tool call 每调一个工具就要多一轮模型请求和 JSON 往返。Code Mode 让模型把多步编排写成一段 Python，在 Monty 沙箱里执行；代码通过 `call_tool()` 调用本会话已授权的工具，工具结果直接回到代码里，最后一次性把输出交回模型。

沙箱本身**没有**文件系统、网络、环境变量和进程能力，只能通过显式传入的宿主函数访问外部。因此 Code Mode 不是新的权限来源，而是工具调用的一种新形态。

## 2. 工具协议

启用后，模型会多看到一个工具：

```json
{
  "name": "code_mode.run",
  "parameters": {
    "code": "Python 代码（必填）"
  }
}
```

代码里可用：

| 名称 | 说明 |
| --- | --- |
| `call_tool(name, arguments=None, **kwargs)` | 调用当前 Code Mode 暴露的工具。成功返回工具结果，失败抛出 `RuntimeError`。`arguments` 是工具参数对象，也可以用关键字参数。 |
| `list_tools()` | 返回可用工具的 `name` / `function` / `description` / `approval_required` 列表（只读发现，不发工具调用）。 |
| `print(...)` | 输出被收集进结果，并实时推送到 `tool.log` 事件，受输出长度上限约束。 |

除了 `call_tool`，每个可用工具还会以 Python 函数暴露：工具名里的点替换为下划线（如 `local_directory.list` → `local_directory_list`），与关键字/内置名冲突时加 `tool_` 前缀。`list_tools()` 返回 `name` / `function` / `description`，模型可以直接按函数名调用；包装函数只接受关键字参数，内部仍走 `call_tool` 和同一条治理链。

示例：

```python
files = call_tool("local_directory.glob", {"pattern": "**/*.py"})
for item in files["matches"][:5]:
    content = call_tool("local_directory.read", path=item["path"])
    print(item["path"], len(content.get("text", "")))
"done"
```

代码最后一个表达式的值作为 `result` 返回。

## 3. 哪些工具会暴露

`code_mode.run` 内部再次做了一遍筛选，只有同时满足以下条件的工具才会出现在 `call_tool` 的允许集合里：

1. 在本轮工具列表里（`offered_tools`），即模型本来就看得到；
2. 注册表里启用，且策略引擎（`PolicyEngine.evaluate_tool`）放行；
3. 默认只允许 `read_only=True` 的工具；`CODE_MODE_ALLOW_WRITE=true` 时才放开写工具；
4. 需要人工审批的工具在 `CODE_MODE_ALLOW_APPROVAL=true`（默认）时也会暴露，并标记 `approval_required`；关闭后不进入 Code Mode；
5. 不在渐进式加载的 deferred 列表里（避免绕过 `tool_search`）；
6. 不在内部控制工具排除名单里（`code_mode.run`、`ask_user`、`spawn_subagent*` 等）。

每次 `call_tool` 仍然走 `ToolGateway`：参数 Schema 校验、策略、配额、审计、secret 解析、结果渲染都复用原有链路。Code Mode 不绕过任何一环。

> 审批感知：模型在代码里调用 `approval_required` 的工具时，沙箱在该调用处暂停（不执行工具），run 进入 `waiting_approval`；审批通过后先由审批端点执行该工具，再恢复 Monty 快照并把结果注入原代码；拒绝则以 `RuntimeError` 注入代码。若代码里还有下一个审批点，会再次暂停。

## 4. 执行流程

```text
agent_loop
  └─ ToolPort.invoke(code_mode.run)
       └─ run_tool 拦截
            ├─ 按 §3 计算允许工具
            ├─ AsyncMonty session（独立 worker 子进程）
            │    └─ call_tool → run_tool(nested=True) → ToolGateway.invoke
            └─ 返回 {ok, stdout, stderr, result, error?}
```

- 默认在执行前做类型检查：按工具 `input_schema` 生成参数存根（嵌套对象在 `additionalProperties=false` 时生成 `TypedDict`）；工具定义可选地提供 `output_schema`，有它时返回类型也会精确生成；`current_time`、`artifact.read/list`、`local_directory.list/glob/grep/read/stat`、`echo` 等常见工具在未显式声明时使用内置默认 `output_schema`，其余工具保持 `Any`。`CODE_MODE_TYPE_CHECK=true` 时由 Monty 校验；参数类型错误、调用不存在的标准库模块会在运行前以 `MontyTypingError` 返回。
- **类型诊断自动重试**：类型检查失败后，工具结果返回 `code_mode_type_error` 和诊断；如果模型直接给出最终回答（没有重试），`finish_turn` 会自动追加一条修正提示并继续运行，最多 `CODE_MODE_TYPE_RETRY_LIMIT` 次，同时记录 `code_mode.type_retry` 事件。
- 运行在 `AsyncMonty` 的 worker 子进程里，宿主函数（`call_tool` / `list_tools` / 工具包装函数）在后端事件循环上执行。
- 进程内复用一个 worker 池（`CODE_MODE_MAX_WORKERS`，按事件循环绑定，进程停机时关闭）；每次调用 checkout 一个 session，用完归还。不跨轮次保留解释器状态。
- `print` 输出通过现有 `tool.log` 事件实时推送到运行流，同时收集进结果。
- 嵌套工具调用会记录 `tool.started` / `tool.result` 事件并产生 `ToolInvocation` 审计记录，和直接调用一致；嵌套 executor 等工具的流式日志也通过 `tool.log` 实时转发；外层 `code_mode.run` 本身也有同一组事件。
- **审批暂停**：遇到 `approval_required` 调用时，用 `feed_start` 停在挂起点，把 `snapshot.dump()` 的字节（base64）、允许工具、待审批调用、已产生的输出与调用次数存入 `runs.code_mode_state`；审批通过后从快照恢复，只消费这一次调用的结果，不重跑此前代码。恢复使用快照自带的解释器状态，审批工具已在端点执行过一次，Code Mode 不会重复执行。
- **大结果旁路**：嵌套工具结果也会走 `maybe_offload`。超过阈值时沙箱拿到摘要信封（`result_omitted: true`、`artifact.invocation_id`、preview），完整结果留在 `ToolInvocation`；Code Mode 启动时会注册并暴露 `artifact.read` / `artifact.list`，代码里或下一轮模型都可以按 `invocation_id` 取回（取回结果本身也可能再次受旁路阈值约束）。
- 不产生执行器产物（没有文件系统能力）；需要产物的任务继续用 `executor` 工具。

## 5. 资源上限

| 配置 | 默认 | 作用 |
| --- | --- | --- |
| `CODE_MODE_TIMEOUT_SECONDS` | 10 | 单次 feed 执行时长上限；同时作为池的 `request_timeout` 兜底基础 |
| `CODE_MODE_MEMORY_MB` | 64 | 沙箱内会话内存上限 |
| `CODE_MODE_MAX_RECURSION_DEPTH` | 100 | Python 递归深度 |
| `CODE_MODE_MAX_CALLS` | 20 | 单次 Code Mode 内 `call_tool` 次数上限 |
| `CODE_MODE_MAX_OUTPUT_CHARS` | 8000 | stdout / stderr / 结果序列化长度上限 |
| `CODE_MODE_MAX_CODE_CHARS` | 20000 | 提交代码长度上限 |
| `CODE_MODE_MAX_SNAPSHOT_BYTES` | 8388608 | 审批暂停时保存的快照原始字节上限；超过则不暂停、本次 Code Mode 失败 |
| `CODE_MODE_SNAPSHOT_HMAC_KEY` | 空 | 配置后给快照做 HMAC-SHA256 签名；为空时只做 SHA-256 完整性校验 |
| `CODE_MODE_SNAPSHOT_HMAC_KEY_PREVIOUS` | 空 | 密钥轮换期间验签旧快照；新快照只用当前 key 签名 |
| `CODE_MODE_SNAPSHOT_BACKEND` | db | 快照存放：`db`（随 run 行进库）或 `storage`（使用 `STORAGE_BACKEND` 配置的 local / webdav / s3 存储后端） |
| `CODE_MODE_MAX_WORKERS` | 2 | 共享 Monty worker 池的最大进程数 |
| `CODE_MODE_TYPE_CHECK` | true | 是否按工具 JSON Schema 生成存根并在执行前做类型检查 |
| `CODE_MODE_TYPE_RETRY_LIMIT` | 1 | 类型检查失败且模型直接收尾时，自动追加修正提示并重试的次数；0 关闭 |
| `CODE_MODE_ALLOW_WRITE` | false | 是否允许非只读工具 |
| `CODE_MODE_ALLOW_APPROVAL` | true | 是否把需要人工审批的工具暴露给 Code Mode（调用时挂起快照） |

超出软上限时沙箱抛 `TimeoutError` / `MemoryError`；池侧 `request_timeout` 作为硬兜底。嵌套工具调用本身使用现有执行器的超时与资源限制。

## 6. 安全边界与已知限制

- **宿主函数拥有后端权限**：`call_tool` 只能调用策略放行的工具，参数仍按不可信输入处理。不要通过改代码把它扩成 `read_file(path)` / `shell(...)` 之类的宽接口。
- **子集限制**：Monty 实现的是 Python 子集，没有第三方包、`socket`/`subprocess`/`threading`/`ctypes`，标准库不完整。错误信息会区分语法错误、运行时错误与类型检查错误。
- **审批断点**：暂停点只在工具调用处；快照默认存入本 run 的数据库行（`runs.code_mode_state`），`CODE_MODE_SNAPSHOT_BACKEND=storage` 时改存现有存储后端，run 行只保留 `snapshot_key`。只恢复本系统生成并记录的标识，不接受外部快照。快照同时保存 SHA-256 与生成它的 Monty 版本，恢复前校验；配置 `CODE_MODE_SNAPSHOT_HMAC_KEY` 时还保存 HMAC-SHA256 签名，恢复时校验失败或缺少签名都会被拒绝；轮换时把旧 key 放到 `CODE_MODE_SNAPSHOT_HMAC_KEY_PREVIOUS`，当前 key 与旧 key 都可验签。快照超过 `CODE_MODE_MAX_SNAPSHOT_BYTES` 时不会暂停而是本次 Code Mode 失败。若审批与快照记录的调用 id 不匹配，会显式报错，不会猜测恢复。
- **配额**：每次 `call_tool` 计入工具调用配额；`CODE_MODE_MAX_CALLS` 限制单次编排内的嵌套调用数。外层 `code_mode.run` 计入运行的工具调用次数；嵌套调用数通过结果的 `tool_calls` 回传 harness，一并计入整次运行的工具调用预算（`max_tool_calls_per_run`）。
- **跨租户/状态**：每个 session 独立；只有等待审批期间才持久化该 run 的快照。快照在恢复时消费、在运行结束/失败/取消/审批超时时清理，存储后端模式下会同步删除外部对象。

## 7. 验证

```bash
cd backend
.venv/Scripts/python.exe -m pytest tests/execution/test_code_mode.py -q
```

覆盖：

- 只读 / 审批 / 策略 / deferred 筛选规则；
- 通过伪造 `invoke` 验证 `call_tool` 只会调用允许集合内的工具；
- 单元级：快照挂起、通过后恢复、拒绝作为异常注入、恢复后不重复执行工具；
- 端到端：模型调用 `code_mode.run`，代码里调用已授权工具，工具结果回到代码，最终结果回灌模型；以及嵌套审批的暂停 → 批准/拒绝 → 恢复。

## 8. 后续

- 类型存根已覆盖简单类型、`enum` / `const`（`Literal`）、`anyOf` / `oneOf`、`array` 元素类型、`additionalProperties=false` 的嵌套对象（`TypedDict`）；允许额外字段或无法静态描述的对象仍回退 `dict[str, Any]`。常见只读工具已有内置默认 `output_schema`，工具显式声明时优先，其余返回类型仍为 `Any`。
- 纯计算场景已通过 executor 的 `monty` 运行时接入，见 [executor-monty-runtime.md](executor-monty-runtime.md)。
- 快照外部存储已支持（`CODE_MODE_SNAPSHOT_BACKEND=storage`）；密钥轮换、大小上限、SHA-256、可选 HMAC 与 Monty 版本校验都已具备。
