# 执行器流式日志

> 对标：Octop 的执行器运行日志（`infra/agents` 侧的运行输出）
> 状态：**已实现**

配套：[执行器输入文件挂载](executor-input-mounts.md)、[执行器网络白名单](executor-network.md)。

## 1. 问题：工具跑起来是一片黑

隔离执行器跑一条命令可能要好几十秒。这段时间里，用户在聊天窗口看到的只有
「⏳ 处理中…」——不知道是在跑、还是卡住了、还是已经死了。

容器里明明在打印东西（一行行处理文件、下载进度、解析日志），但那些输出被
**收集在执行结束后一次性返回**。对用户来说就是"卡住了"，对排查来说也是
"结束后才知道出错了"。

## 2. 根因：输出通道只有一个，而且是"最后才读"

执行器的协议是：stdin 写 `ExecutionRequest`，stdout 读 `ExecutionResult`——
**一个请求、一个结果**，中间过程无处可放。

容器输出原先的走法是：Docker 的 stdout/stderr 重定向到两个文件，容器跑完后
再读回来、按上限截断、塞进结果 JSON 的 `stdout` / `stderr` 字段。

所以要"流式"，得先回答：**中间过程走哪条通道？**

三条路：

1. **塞进 stdout**：不行。stdout 是协议通道，最后只能有一个 JSON 结果，
   掺别的东西会破坏协议——而且 `ExecutionRequest` 标了 `deny_unknown_fields`，
   老二进制见到多出来的字段会拒绝整个请求，这条路走不通。
2. **塞进结果 JSON**：那还是"最后才看得到"，不叫流式。
3. **另开一条通道**：执行器自己的 **stderr**。

选第三条。stderr 之前是空着的，用它转发对**老客户端零影响**：老客户端只读
stdout，行为完全不变；新客户端额外读 stderr 就能拿到过程输出。

## 3. 方案

### 3.1 Rust 侧：边跑边转发

`rust-executor/src/docker.rs` 新增日志转发：

- 一个后台任务每 200ms 轮询那两个日志文件，把**新增内容**切行，写成 NDJSON
  发到执行器自己的 stderr：`{"stream":"stdout","text":"..."}`。
- 只转发新增部分（按文件偏移量记），同一段内容不会被转发两次。
- **半行必须留着**：容器输出是按字节写进文件的，一次轮询很可能切在行中间。
  少了这一步，每 200ms 就多出一堆半截行。切行逻辑单独拆成
  `split_complete_lines`，有单测。
- 转发总量有上限（256 KB）：容器可以打印任意多东西，转发不能变成无上限的出口。
- 收尾最多等 2 秒：没人读 stderr 时写管道会阻塞，这时不能把整个执行器卡死。

**为什么轮询文件而不是直接 pipe 容器输出**：pipe 要改现有「先落文件、结束后按
上限读回」的结构，而产物统计与输出截断都依赖那个结构。改成边转发边落文件，
行为不变。

### 3.2 Python 侧：并发读 stderr

`services/executor_client.py` 原来用 `process.communicate(raw)`——它会一次
读完 stdout 和 stderr，中间过程自然就没了。改成：

- 手动写 stdin、关闭；
- 起一个后台任务 `readline()` 读 stderr，每行解析后回调 `on_log(stream, text)`；
- 同时 `process.stdout.read()` 读结果。

`parse_log_line` 认 NDJSON；**认不出来的行按原始 stderr 处理**——执行器崩了
或者老版本没这功能时，至少还能把它的抱怨显示出来，而不是整段丢掉。

### 3.3 事件与实时流

日志有两份去处：

- **运行事件**（`tool.log`）：落库，断线重连后还能回看。落库的行数有上限
  （每次工具调用 50 行）——一个话痨工具打印几千行，不该把运行事件表灌满。
- **实时流**（SSE `tool.log`）：执行过程当场显示。

实时流这条要穿过一个障碍：工具调用是生成器里一个 `await` 的黑盒，等它跑完
中间发生了什么外面看不到。解法是让日志行进队列，生成器在「工具结束」和
「有新日志」两个任务之间来回等（`asyncio.wait(FIRST_COMPLETED)`），谁先来
先处理谁。

**日志不进工具结果**。工具结果是要给模型看的，日志是给人看的；混进去会
污染上下文预算。有专门一条用例守这个。

## 4. 边界

| 边界 | 处理 |
|---|---|
| 老执行器二进制（没有转发） | 一切照旧，只是没有日志 |
| 老 Python 客户端 + 新执行器 | 只读 stdout 的客户端不受影响，stderr 被忽略 |
| 新 Python 客户端 + 老执行器 | stderr 没内容 → 没有日志，功能不受影响 |
| 执行器崩了 / stderr 不是 NDJSON | 原样显示成 stderr 行 |
| 容器输出超过 256 KB | 停止转发（容器本身的输出仍按既有上限截断进结果） |
| 一次工具调用日志超过 50 行 | 运行事件只记前 50 行；实时流不限 |
| 日志泵被取消 | 泵任务在客户端的 `finally` 里收尾，最多等 2 秒 |

## 5. 明确不做

- **不做日志全文检索**。日志是过程输出，不是资产；要留证据用审计与运行事件。
- **不把日志写进模型上下文**。上下文预算有限，过程日志对它没价值。
- **不做日志级别**。容器输出没有级别的概念，一律原样转发。
- **不让容器控制转发格式**。转发格式由执行器定（NDJSON），容器输出会被
  转义成字符串塞进 `text`。
- **不保留历史日志**。实时流过去就没了；要回看看运行事件（同样有上限）。

## 6. 实现位置

| 关注点 | 位置 |
|---|---|
| 日志转发（Rust） | `rust-executor/src/docker.rs` `LogRelay` / `relay_task` / `split_complete_lines` |
| 日志行格式 | `rust-executor/src/protocol.rs` `LogLine` |
| 读 stderr（Python） | `backend/app/services/executor_client.py` `_pump_logs` / `parse_log_line` |
| 回调贯通 | `services/tool_executor.py` → `services/tool_gateway.py` → `services/agent_runtime.py` `_run_tool` |
| 运行事件 | `services/agent_runtime.py` `handle_log`（`tool.log`） |
| 实时流 | `services/agent_runtime.py` `_respond_stream`（队列 + `asyncio.wait`） |
| 前端展示 | `frontend/src/App.tsx`（`onToolLog` → `streamLogs`）、`frontend/src/api.ts` |

## 7. 测试

### Rust（37 条，其中 6 条新增）

- 半行保留：轮询切在行中间时，半行留到下一轮，不当成完整行发出去；
- `\r\n` 的处理、空输入；
- 转发不重复：同样的内容轮询两次只发一次；追加内容只发新增部分；
- 收尾把没有换行符的尾巴也发出去；
- NDJSON 序列化后不含换行（一条日志就是一行）。

### Python（10 条）

- 客户端收到日志行，`stream` 字段分得对；
- 没有日志回调时一切照旧；
- 非 NDJSON 的一行按 stderr 原样显示；
- 运行事件里有 `tool.log`，内容与顺序对得上；
- **日志不进工具结果**；
- 执行器不写日志时没有 `tool.log` 事件；
- 实时流里有 `tool.log`，且排在 `tool.result` 之前。

### 负例验证

把「日志不进运行事件」「实时流不吐日志」「客户端不读 stderr」「Rust 侧不保留
半行」逐个改坏一次，确认对应用例真的会红（20/20）。

另外，靠 `tests/fixtures/fake_executor.py` 的 `stream_logs` 模式在没有 Docker
的环境里验证整条链路。**它写日志时必须按 UTF-8 字节写**：Windows 上
`sys.stderr` 用的是控制台编码（GBK），按控制台编码写，客户端解出来就是乱码——
测的就不是真实协议了。
