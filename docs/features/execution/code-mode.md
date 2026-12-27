# Code Mode（Monty 轻量 Python 编排）

> 状态：**已实现，默认关闭**（`CODE_MODE_ENABLED=true` 打开）。
> 背景与取舍见 [monty-borrowing-analysis.md](monty-borrowing-analysis.md)。
> 这是该分析稿的 Phase 1：只读工具 + 无需审批，重活仍走现有容器执行器。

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
| `list_tools()` | 返回可用工具的 `name` / `description` 列表（只读发现，不发工具调用）。 |
| `print(...)` | 输出被收集进结果，受输出长度上限约束。 |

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
4. 不要求人工审批：`requires_approval=False`、没有 `approval_flow_id`，策略也没有附加审批流；
5. 不在渐进式加载的 deferred 列表里（避免绕过 `tool_search`）；
6. 不在内部控制工具排除名单里（`code_mode.run`、`ask_user`、`spawn_subagent*` 等）。

每次 `call_tool` 仍然走 `ToolGateway`：参数 Schema 校验、策略、配额、审计、secret 解析、结果渲染都复用原有链路。Code Mode 不绕过任何一环。

> 默认不允许需要人工审批的工具进入 Code Mode。模型若尝试调用，会在沙箱里得到「不可用/未授权」错误，需要回退为普通 tool call。审批感知的挂起/恢复留给后续阶段。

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

- 运行在 `AsyncMonty` 的 worker 子进程里，宿主函数（`call_tool` / `list_tools`）在后端事件循环上执行。
- 每次 Code Mode 调用新建一个池和 session，用完即关；不跨轮次保留解释器状态。
- 嵌套工具调用会记录 `tool.started` / `tool.result` 事件并产生 `ToolInvocation` 审计记录，和直接调用一致；外层 `code_mode.run` 本身也有同一组事件。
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
| `CODE_MODE_ALLOW_WRITE` | false | 是否允许非只读工具 |

超出软上限时沙箱抛 `TimeoutError` / `MemoryError`；池侧 `request_timeout` 作为硬兜底。嵌套工具调用本身使用现有执行器的超时与资源限制。

## 6. 安全边界与已知限制

- **宿主函数拥有后端权限**：`call_tool` 只能调用策略放行的工具，参数仍按不可信输入处理。不要通过改代码把它扩成 `read_file(path)` / `shell(...)` 之类的宽接口。
- **子集限制**：Monty 实现的是 Python 子集，没有第三方包、`socket`/`subprocess`/`threading`/`ctypes`，标准库不完整。错误信息会区分语法错误、运行时错误与类型检查错误。
- **审批断点**：Code Mode 内不处理人工审批。需要审批的工具不会暴露；若运行时策略变化导致嵌套调用返回 `pending_approval`，会按现有中断路径暂停运行（结果可能表现为从普通工具调用继续），这是已知边界。
- **配额**：每次 `call_tool` 计入工具调用配额；`CODE_MODE_MAX_CALLS` 限制单次编排内的嵌套调用数。外层 `code_mode.run` 计入运行的工具调用次数。
- **跨租户/状态**：每个 session 独立、用完关闭；不持久化解释器快照。

## 7. 验证

```bash
cd backend
.venv/Scripts/python.exe -m pytest tests/execution/test_code_mode.py -q
```

覆盖：

- 只读 / 审批 / 策略 / deferred 筛选规则；
- 通过伪造 `invoke` 验证 `call_tool` 只会调用允许集合内的工具；
- 端到端：模型调用 `code_mode.run`，代码里调用已授权工具，工具结果回到代码，最终结果回灌模型。

## 8. 后续

- 审批感知的 Code Mode：遇到需要审批的工具时挂起 session，审批通过后恢复（需要快照签名/版本策略）。
- 把工具生成为强类型函数，而不是统一 `call_tool`。
- 池化热 worker，降低每次调用创建 worker 的开销。
- 评估把纯计算场景接入 Monty 作为 `executor` 的轻量后端（分析稿 Phase 3）。
