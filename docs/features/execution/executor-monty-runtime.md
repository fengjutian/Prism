# Executor 的 `monty` 运行时（纯计算 Python 轻量后端）

> 状态：**已实现，显式选择才启用**。对应 [monty-borrowing-analysis.md](monty-borrowing-analysis.md) 的 Phase 3。
> 它复用 Code Mode 的 Monty 沙箱，但**不提供工具调用、文件系统和网络**，只跑纯计算 Python。

## 1. 什么时候用

现有 `execution_type=executor` 的 `python` 运行时每次都要起容器，纯计算（数据清洗、聚合、文本处理）也要付冷启动成本。`monty` 运行时把这类任务交给 Rust 实现的语言级沙箱：

- 没有容器、没有 Docker daemon 依赖；
- 没有文件系统、网络、环境变量、子进程；
- 毫秒级启动（共享 worker 池）；
- 不支持第三方包，标准库是 Monty 子集。

需要读写文件、装依赖、生成 Office 产物、访问网络的任务，继续用 `python` / `shell` 运行时。

## 2. 工具定义

沿用 `execution_type=executor`，只把 `config.runtime` 设为 `monty`：

```json
{
  "name": "run_python",
  "execution_type": "executor",
  "config": {"runtime": "monty"},
  "input_schema": {
    "type": "object",
    "properties": {"command": {"type": "string"}},
    "required": ["command"]
  }
}
```

- 代码仍然放在调用参数里（默认 `command`，可被 `config.command_argument` 改名）；命令必须来自模型参数，不能写进 `config`。
- 注册时会拒绝会带来“不存在的文件系统/网络”的配置：`config.image`、`config.inputs`、非 `none` 的 `config.network`。
- 执行时若误用于 `shell.exec` 或目录受限的工作区场景，会显式失败，不会悄悄降级。

## 3. 执行与返回

```text
_execute_executor(runtime=monty)
  └─ code_mode.run_code_mode(allowed_tools=[], timeout=tool.timeout)
       └─ Monty 共享 worker 池
            ├─ print → on_log → tool.log 事件（实时）
            └─ 返回 stdout / stderr / 结果
```

返回结构与现有 executor 结果对齐：

| 字段 | 说明 |
| --- | --- |
| `exit_code` | 代码成功为 0，运行时/类型/语法错误为 1 |
| `stdout` / `stderr` | 输出；错误信息追加在 `stderr` |
| `stdout_truncated` 等 | 固定为 `false` / `false` / 非二进制（输出由 Code Mode 的长度上限裁剪） |
| `duration_ms` | 本次执行耗时 |
| `artifacts` | 恒为空（没有文件系统能力） |
| `result` | 最后一个表达式的值（可 JSON 序列化时） |

类型检查默认开启（`CODE_MODE_TYPE_CHECK`），工具调用与不存在的标准库模块会在运行前报错。

## 4. 资源与安全

- 超时取 `min(tool.timeout_seconds, EXECUTOR_TIMEOUT_SECONDS)`；Monty 侧再用 `max_feed_duration_secs` + 宿主 `request_timeout` 兜底。
- 内存、递归深度、嵌套调用次数、输出长度沿用 `CODE_MODE_*` 配置。
- 沙箱没有宿主能力；`allowed_tools=[]`，`call_tool` 即使被调用也只会得到「工具不可用」错误。
- 因为完全没有文件系统与网络，`PolicyEngine.tool_has_directory_isolation` 将 `runtime=monty` 视为已接入目录隔离，不依赖 Docker 执行器。

## 5. 验证

```bash
cd backend
.venv/Scripts/python.exe -m pytest tests/execution/test_executor_monty.py -q
```

覆盖：不依赖 Docker 执行纯计算、Python 错误映射到 `exit_code=1` / `stderr`、拒绝 `shell.exec`、注册时拒绝 image/inputs/network。

## 6. 限制与后续

- 不支持工具调用（需要编排工具请用 Code Mode 或 `executor`）。
- 不支持文件、网络、第三方包、Office 产物。
- 输出长度复用 `CODE_MODE_MAX_OUTPUT_CHARS`，不是 `EXECUTOR_MAX_OUTPUT_BYTES`；两者语义不同（字符 vs 字节）。
- 审批、配额、审计走现有 executor 工具链路，不因运行时不同而改变。
