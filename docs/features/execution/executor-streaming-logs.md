# 执行中流式日志

> 对标对象：Octop「执行过程中实时回传容器输出」（V0.3 Execution 补齐项）
> 状态：**已实现**
> 目标版本：V0.3

## 1. 问题

隔离执行器此前是「**跑完才给结果**」的：

- Rust 侧把容器的 stdout/stderr **重定向到文件**，容器退出后再读文件；
- Python 侧用 `process.communicate()` 一次性等子进程结束；
- 前端只在运行结束后拿到一个完整结果。

这对长任务是很难受的。一个跑 5 分钟的爬虫、一次训练、一次压测，用户盯着一个
不动的界面，既不知道进度，也没法判断「是在跑还是卡死了」——唯一的反馈是等。

更要命的是**超时**。超时是 30 秒、60 秒这种量级的限制，用户等满超时才知道
「原来它 5 秒就卡住了」。可是在超时之前用户什么都看不到。

## 2. 根因

不是「没做实时」这么简单，是三层各自都缺一块：

1. **Rust 侧**：stdout/stderr 用 `Stdio::from(File)` 落到临时文件，
   进程不退出就读不到内容。要流式，**输出必须是管道**。
2. **协议侧**：v1 的输出是「一个 JSON 对象」，**没有位置放中间态**。
   日志和结果不能塞进同一个对象——结果要等容器退出才有。
3. **Python 侧**：`communicate()` 会等 EOF，一次性收全部。要边跑边收，
   必须**按行读**。

所以这件事不是「加个回调」，而是**输出格式要换**：从「单个 JSON」换成「NDJSON 流」。

## 3. 方案

### 3.1 协议升到 v2，输出改成 NDJSON

`rust-executor/src/protocol.rs:18` 的 `SCHEMA_VERSION` 从 `"1"` 升到 `"2"`。
输出是**每行一个 JSON**：

```json
{"schema_version":"2","kind":"log","stream":"stdout","text":"hello"}
{"schema_version":"2","kind":"log","stream":"stderr","text":"warning: ..."}
{"schema_version":"2","status":"succeeded","exit_code":0,"stdout":"hello\n", ...}
```

规则：

- 带 `kind: "log"` 的是**执行期间**流出的日志帧，先到；
- **最后一行**是 `ExecutionResult`，没有 `kind` 字段；
- 日志帧按行切分，`text` **不含换行**；没写进日志的尾部内容仍然进
  结果里的 `stdout`/`stderr`。

`LogFrame` 的定义在 `rust-executor/src/protocol.rs:605`，
序列化入口 `to_ndjson()` 在 `protocol.rs:626`。

> **为什么结果帧放最后一行而不是给每帧加个序号**：
> 顺序即语义。Python 侧只要「读到没有 `kind` 的那行就是结果」，
> 不需要维护计数器，也不需要处理乱序。容器退出后管道关闭，
> 结果帧自然落在末尾。

### 3.2 Rust 侧：stdout/stderr 改管道 + `LogSink`

`rust-executor/src/docker.rs:322` 把 `Stdio::piped()` 接上，
两个读取任务并发跑（`docker.rs:344`）：

```rust
let stdout_task = spawn_reader(stdout_pipe, stdout_file, "stdout", sink.clone());
let stderr_task = spawn_reader(stderr_pipe, stderr_file, "stderr", sink);
```

`spawn_reader`（`docker.rs:372`）按行切分推送；**行不完整时留着等下一批**，
管道关闭时才把剩余内容作为最后一行推出去——这样不会把一行劈成两半。

日志出口抽成 trait（`docker.rs:42`）：

```rust
pub trait LogSink: Send {
    fn push(&mut self, stream: &str, text: &str);
}
```

抽 trait 的目的是**可测**：单测里用一个收集器接住所有行，断言收到了什么。
`Send` 是必须的——读取任务是多线程运行时上的。

stdout/stderr 两个任务要写同一个出口，所以用互斥量串行化
（`LogSinkRef = Arc<Mutex<dyn LogSink>>`，`docker.rs:56`）。

> **文件不是被替换了，是变成了「兜底快照」**：管道读到的内容**同时写进文件**，
> 最终结果里的 `stdout`/`stderr` 与流式看到的内容是**同一份**。
> 这条不能省——否则「流式看到的」和「结果里的」会不一致，
> 重连方拿到的结果和实时看到的内容对不上。

### 3.3 Python 侧：按行读 + 回调

`backend/app/services/execution/executor_client.py:317` 的 `_read_stream`：

```python
while True:
    line = await process.stdout.readline()
    if not line:
        break
    payload = json.loads(line)
    if payload.get("kind") == "log":
        on_log(ExecutorLogLine(stream=..., text=...))
        continue
    result = payload          # 最后一条是结果
```

三个细节：

- **stderr 单独读掉**（`_drain`，`executor_client.py:173`）。子进程的 stderr
  不进协议，但要读——不读会写满管道把子进程卡住。
- **非 JSON 行只记 warning 并跳过**（`executor_client.py:351`），
  不能因为一行脏数据就丢掉整次执行的结果。
- **只有日志没有结果 = 错误**（`executor_client.py:371`）。执行器崩了就是崩了，
  不能返回「成功但没输出」。

回调一路透传下去：`ExecutorClient.run()` → `tool_executor._execute_executor()`
→ `tool_gateway.invoke()`，每一层都加一个 `on_log` 形参。

### 3.4 运行时：日志走 SSE，不落库

`backend/app/services/agents/runtime/agent_runtime.py:852` 的 `_tool_log_sink`：

```python
channel.publish({
    "type": "tool.log",
    "tool": call.name,
    "stream": line.stream,
    "text": line.text,
})
```

投到 `get_run_hub().get(run_id)` 的 SSE 通道，与模型 delta 走同一条通道。

**增量日志不落库**：与模型 delta 同规矩——只记一条汇总 RunEvent
（`tool.log.summary`，`agent_runtime.py:830`），内容是字符数。
重连方知道「有过这些输出」，但拿不回全文。

> 为什么不多存一点：执行器输出是**运行时的中间态**，不是结果。
> 结果在 `tool.result` 里已经有了（完整 stdout/stderr）。
> 把中间态也存进库，数据库会按执行的分钟数而不是按事件数膨胀，
> 而用户几乎从来不回看它。

### 3.5 前端：折叠块 + 20000 字符上限

- `frontend/src/api.ts:251` 新增 `onToolLog?(tool, stream, text)` 回调，
  `api.ts:274` 分发 `tool.log` 事件；
- `frontend/src/stores/chat/index.ts:84` 新增 `streamLogs` 状态，
  `appendStreamLog`（`chat.ts:48`）累计上限 **20000 字符**，超了丢最旧的、
  保留尾部；单条超限则截断它的正文、保留尾部；
- `frontend/src/features/chat/ChatPanel.tsx:28` 的 `StreamLogBlock`
  用原生 `<details>`（默认展开），stdout/stderr 分色，等宽字体；
- `frontend/src/features/chat/messages/streamlog.css` 里 `max-height:220px; overflow:auto`。

> **上限为什么在 20000 字符**：执行器输出可以是几 MB 的日志，
> 全塞进 SSE 会把浏览器撑爆。丢最旧的、保留尾部，是因为
> **尾部才是有用的**——出错信息基本都在最后。

## 4. 边界（不做什么）

- **不落库增量日志**。只存一条 `tool.log.summary`（字符数）。
  要看全文只能在运行期间看，或看结果里的 `stdout`/`stderr`。
- **不做日志检索 / 全文搜索**。日志是运行期观察手段，不是审计对象。
- **不做回放**。运行结束后前端不再保留日志块（`busy` 分支才渲染）。
  持久化日志是另一个产品决策，不在这里顺手做掉。
- **不改超时语义**。流式只是让人**看得见**，超时时长本身没变。
- **不保证行边界**。日志按行切分推送；容器写一半就退出的内容，
  会在管道关闭时作为最后一段推出来。
- **不给非执行器工具加流式**。只有 `execution_type=executor` 有容器输出可流。
- **不背压**。日志帧是「尽力推送」：前端连接断了就丢，不会阻塞执行。

## 5. 验证

- `rust-executor/src/docker.rs` 单测：假 docker 端到端流式——
  断言日志帧**先于**结果帧到达、内容按行切分、stderr 单独成流。
- `backend/tests/execution/test_executor_v03.py` 12 条，其中 5 条覆盖流式：
  日志帧先于结果、可选回调不影响主流程、
  **只有日志没有结果要报错**、SSE 端到端出 `tool.log` 事件、
  `tool.log.summary` 落库。
- `backend/tests/fixtures/fake_executor.py` 升级到协议 v2，
  新增 `streaming` 模式（先吐 3 行 stdout + 1 行 stderr，再吐结果）。
- 前端 `npm run build` 通过。

## 6. 部署注意

**Python 后端与 Rust 执行器必须同步升级。** v1 → v2 是破坏性变更：

- 旧 Python + 新 Rust：Python 按单 JSON 解析，遇到第一行日志帧就解析失败；
- 新 Python + 旧 Rust：新 Python 会把旧 Rust 输出的**整个 JSON** 当成
  第一行，读到没有 `kind` 的行就当成结果——恰好能工作，
  但 `network`/`sandbox` 字段缺失，会被 Rust 侧按默认值处理，
  **白名单与沙箱后端静默失效**。

所以升级顺序必须**先升 Rust 二进制，再升后端**。
