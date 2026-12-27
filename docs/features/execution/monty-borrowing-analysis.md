# Monty 借鉴分析：轻量 Python 沙箱与 Code Mode 集成设计

> 状态：**Phase 1（只读工具 Code Mode）与 Phase 3（executor `monty` 运行时）已实现**；见 [code-mode.md](code-mode.md) 与 [executor-monty-runtime.md](executor-monty-runtime.md)。其余阶段仍为设计稿。
> 参考对象：[pydantic/monty](https://github.com/pydantic/monty)（MIT，Rust 实现的、面向 AI 生成代码的 Python 沙箱）。
> 本文回答三件事：Monty 有什么值得借、Prism 现有执行链路缺什么、如果要接应该怎么接而不破坏现有安全边界。

## 0. 结论摘要

| 问题 | 结论 |
| --- | --- |
| 要不要用 Monty 替换现有 Rust 执行器？ | **不替换。** Prism 现有执行器是进程/容器级隔离，强在真实运行时、第三方依赖、文件与 Office 能力；Monty 是语言级沙箱，强在零 OS 能力、毫秒级启动、暂停/恢复。两者是互补关系。 |
| 最值得借的是什么？ | **能力注入（capability injection）+ 挂起/恢复 + 协同式资源上限 + 快照不可信原则。** 这四点比「再实现一个 Python 解释器」本身更通用。 |
| 最建议先落地什么？ | **Code Mode**：让模型写一段 Python 直接编排 Prism 工具（工具注册成宿主函数），减少多轮 JSON tool call；重活仍走现有容器执行器。 |
| 最大风险是什么？ | 宿主函数运行在后端进程里、拥有后端权限。Monty 只保证「沙箱碰不到没给它的东西」，**不保证你给它的东西安全**。因此安全边界必须落在 ToolGateway 和宿主函数实现上。 |
| 建议的交付节奏 | Phase 0 验证 Monty 子集与部署形态 → Phase 1 只读工具的 Code Mode（默认关闭）→ Phase 2 审批/写工具 → Phase 3 纯计算轻量执行后端。每阶段独立开关、可回退。 |

## 1. Monty 是什么

### 1.1 定位与形态

Monty 解决的不是「隔离不够强」，而是「容器沙箱太重」：为 LLM 生成的代码提供延迟、复杂度、成本都远低于容器的执行环境。官方给的延迟数字是：运行中的池里 checkout 一次 **<1ms**，而容器/沙箱服务约 1500ms（Agent Sandboxes 经网络约 20ms）。它提供三种分发形态：

- Python：`pip install pydantic-monty`（Python 侧通过本地子进程 worker 运行，带 `request_timeout` 等宿主侧硬超时）；
- JavaScript/TypeScript：`@pydantic/monty`；
- Rust：`monty` crate。

在 Pydantic 自己的体系里，它被用作 **Code Mode** 的执行器：模型写的代码可以直接调用宿主暴露的函数。

### 1.2 四个关键机制

1. **能力注入，而非权限过滤。**
   默认情况下沙箱没有文件系统、环境变量、网络、进程。它接触外部只有三条路，全部显式传入：宿主函数（`external_lookup` / `external_modules`）、宿主对象（`ClassInstance` / `ClassType`）、文件系统挂载（mounts）。没有给的东西不是「被拦截」，而是字节码虚拟机里根本没有这个操作。

2. **挂起/恢复（suspend / resume）。**
   遇到未定义名字或宿主调用时，解释器不是「调用出去」，而是停下并把控制权交回宿主；宿主算完结果再恢复。这个暂停点可以序列化成快照（`dump()`），之后在另一个进程甚至另一台机器恢复。快照按发生时机分：会话 dump（feed 之间）与执行中快照（挂起点，含调用栈）。

3. **协同式资源上限 + 宿主硬兜底。**
   上限包括 `max_memory`、`max_feed_duration_secs`、`max_turn_duration_secs`、`max_recursion_depth`、`max_suspensions`、`max_total_sleep_secs`、`gc_interval`。解释器在检查点轮询，能主动抛 `MemoryError` / `TimeoutError`；但原生操作可能越过软上限，因此池还提供 `request_timeout` 和宽限期作为硬兜底（直接杀 worker）。文档明确承认：**软上限不是强保证，硬上限才是。**

4. **快照按不可信数据处理。**
   文档明确要求：只恢复来自可信、兼容生产者的未修改快照，调用方负责来源与完整性校验；Monty 不做认证。这一点对多租户平台尤其重要。

### 1.3 安全模型边界

Monty 自称是**语言级沙箱**，不是 OS 级沙箱：没有容器、没有 seccomp、没有 VM。好处是攻击面极小（没有 FFI、不能调用原生代码）；但要注意：

- 例外能力：默认会读时钟、从 OS 取随机种子（都可关闭/自定义）；
- 宿主函数、宿主对象方法、挂载 I/O 都运行在宿主侧，**拥有宿主进程的完整权限**；
- 快照不认证、不完整校验；解释器/解析器本身的 bug 仍然存在（Rust 内存安全只覆盖一部分风险）。

### 1.4 Python 子集（与 Prism 最相关的限制）

Monty 不是完整 CPython，也不打算完整。已支持：函数/闭包/生成器/lambda、类与多数 dunder、dataclass（`eq`/`frozen`）、推导式、`try/except/finally`、`match`、`with`、f-string、`async/await` 与精简 `asyncio`（`run`/`gather`/`create_task`/`wait`/`sleep`）、基础 typing。标准库只覆盖一个子集（`json`、`math`、`re`、`csv`、`datetime`、`decimal`、`collections`、`itertools`、`functools`、`pathlib`、`os` 子集、`base64`、`hashlib` 等，外加内置的 `pydantic` 子集）。**明确没有**：第三方包、`sys.path`/site-packages、`enum`、`struct`、`logging`、`uuid`、`urllib`、`compile`/`globals`/`__import__`，以及 `socket`/`subprocess`/`threading`/`ctypes`（按设计缺席）。部分行为与 CPython 有差异（`enumerate`/`zip`/`reversed` 是急切的、`re` 用 Rust 的 `fancy-regex`、`__getattr__` 家族被忽略等）。

这决定了：**依赖第三方库、读写真实文件、生成 Office 文档的代码不能交给 Monty**，仍应走现有执行器。Monty 适合的是「纯计算 + 调工具」的编排型代码。

## 2. Prism 现状（与借鉴相关的部分）

### 2.1 工具调用链路

模型以 JSON tool call 提出请求 → `ToolGateway` 统一做 schema 校验、策略授权、人工审批、审计、配额与结果旁路 → `execute_tool` 按 `execution_type` 分派到 `builtin` / `mcp` / `executor` / `plugin`。安全姿态是 **deny-by-default**，模型只能提出调用，不能给自己授权。人工审批（HITL）的暂停点持久化在数据库（`ToolApproval` + 消息检查点 + `waiting_approval`），重启后仍然有效，支持多级审批链与超时过期。

### 2.2 执行器链路

`execution_type=executor` 的工具经 `ExecutorClient` 启动一次 `agent-executor` 子进程，stdin 写 `ExecutionRequest`、stdout 读 NDJSON 事件；执行器再把任务放进 Docker / gVisor / bwrap / OCI / Firecracker 等沙箱后端。它已经有文件挂载、网络白名单/出口代理、产物收集、持久化任务队列（租约、心跳、取消、崩溃恢复）等能力。

### 2.3 Agent 循环

Agent Harness 是独立的 `prism-harness` 包，一个 async generator 循环 + 若干钩子，`ModelPort` / `ToolPort` 由平台适配。治理链仍完整留在 `ToolGateway`，没有被拆进钩子。

### 2.4 现有链路的两类成本

| 成本 | 表现 | 根因 |
| --- | --- | --- |
| 多步编排的往返成本 | 每调一个工具就多一轮模型请求；N 个工具 = N 次模型往返 + N 次 JSON 往返 | 编排逻辑由模型在多轮 tool call 里完成 |
| 执行器冷启动成本 | 纯计算也要起容器/子进程；执行器调用本身是「一次调用一个子进程」 | 隔离单位是进程/容器，粒度偏重 |

同时，Prism 的审批与检查点已经运行在**工具调用粒度**，而 Monty 的价值之一是把暂停点下沉到**代码执行中**。这是一个值得设计、但不建议一步到位的点（见 §4.3）。

## 3. 借鉴什么，不照搬什么

| 借鉴 | 理由 | 不照搬 | 理由 |
| --- | --- | --- | --- |
| 能力注入、最小权限 | 与 Prism 的 deny-by-default、工具白名单天然契合 | 直接把 Monty 解释器嵌进 API/Web 进程 | 解释器 bug、内存压力和宿主函数都在主进程里；应跑在独立 worker 子进程 |
| 挂起/恢复 | 工具调用可中途暂停等待审批/外部结果 | 把二进制快照当作唯一/长期状态源 | Prism 的 DB 检查点已可审计、可迁移；二进制快照需签名、版本化、生命周期治理 |
| 软上限 + 硬兜底 | 清晰的 `MemoryError`/`TimeoutError` 比「容器被杀」更可解释 | 用语言级沙箱替换容器作为高风险代码的默认隔离 | 真实依赖、文件、Office、网络仍需容器；高风险任务应保留强隔离 |
| 池化热 worker | 降低延迟；配合每 worker checkout 数回收 | 把「Python 3.15 子集」当作完整 CPython 宣传 | 需在提示与类型检查中如实暴露子集，避免静默失败 |
| 预执行类型检查 | 在运行前发现不支持的 API | 让 Code Mode 绕过 ToolGateway 直连执行器/文件 | 会绕过策略、审批、审计、配额，绝对禁止 |

## 4. 方案设计

### 4.1 分层位置

```text
模型 tool call（现有，保留）
   └─ ToolGateway（schema / policy / approval / audit / quota）
        └─ execute_tool
             ├─ builtin / mcp / plugin
             ├─ executor  ──► Rust Executor ──► Docker / gVisor / bwrap / OCI / Firecracker
             └─ code_mode ──► Monty worker（新增，可选）──► 宿主函数 ──► 回到 ToolGateway
```

关键约束：**Code Mode 不是旁路，而是 ToolGateway 的一种新调用形态。** 代码里的每次宿主函数调用都必须重新走一遍 Gateway 的 schema、策略、审批、审计与配额，语义与模型直接发起一次 tool call 完全等价。

### 4.2 方案 A：Code Mode（建议最先做）

**产品形态。** 某个 Agent（或某类会话）可以启用 `code_mode`。启用后，模型除了普通 tool call，还可以输出一个 Python 代码块；平台在 Monty 里执行它。代码可见的工具 = 该 Agent 当前策略允许的工具集合，通过宿主函数暴露。

**工具暴露方式（二选一，建议都做）。**

1. 通用入口：`call_tool("workspace.managed_read", {...})`；
2. 由工具 JSON Schema 生成的强类型包装（如 `workspace_managed_read(path=...)`），附签名与 docstring，便于模型一次写对，也更利于预执行类型检查。

**执行流程。**

1. 进入 run 的某一步时，构建本次 code-mode 会话：读取已授权工具 → 生成函数映射（只包含允许的）→ 建立 Monty session，设置资源上限；
2. `external_lookup` 中每个函数都只做一件事：把参数交给 `ToolGateway`，拿回结果（或异常）再返回给沙箱；
3. 沙箱输出（stdout、返回值、异常）按现有输出字节上限截断后写回消息/事件；
4. 代码执行产生的工具调用，按现有 `tool.call` / `tool.result` 事件上报，UI 与审计不需要新协议。

**审批怎么处理。**

- v1（推荐）：**Code Mode 只暴露不需要人工审批的工具**。需要审批的工具不在本次 `external_lookup` 里，模型若尝试调用会得到明确的 `NameError`/协议错误，随后可回退为普通 tool call。简单、可证明不绕过审批。
- v2：允许在代码执行中遇到审批点。利用 Monty 的挂起把当前会话快照下来，把「待审批工具调用 + 运行检查点」落库，run 进入 `waiting_approval`；审批通过后恢复快照继续。这需要处理快照版本兼容、存储、签名与租户隔离，复杂度显著，单独评估。
- 无论哪一版，**审批前不得执行宿主函数**；`ExternalModule`/函数解析只能返回「待审批」信号，不能先产生副作用。

**资源与并发。**

- 映射 `max_memory`、`max_feed_duration_secs`、`max_turn_duration_secs`、`max_recursion_depth`、`max_suspensions`；宿主侧再加 `request_timeout` 与宽限期。
- 复用现有 `executor_*` 上限的命名与运维语义，必要时新增 `code_mode_*` 配置，默认关闭。
- worker 子进程按租户/并发配额管理，定期回收；内存基线按进程数计入容量规划（Monty 文档提示 `max_memory` 不覆盖宿主与线程栈）。

**会话生命周期。**

- v1：code-mode session 只存活于一次 run 步骤内，不跨 run 持久化；不把快照写入数据库。
- 若需要跨轮保留解释器状态，优先评估「重新喂入」而不是长期保存快照；确需保存时再加签名与 TTL。

**限制与提示。**

- 系统提示里明确：可用标准库子集、不能 `pip install`、不能读写真实文件（除非通过工具）、代码里调用工具的约定。
- 建议对生成的代码先做一次类型检查（Monty 的 `check` 能力）或至少在错误信息中区分「子集不支持」与「逻辑错误」，避免模型误以为平台坏了。

### 4.3 方案 B：轻量执行后端（Phase 3）

给「只做计算、无需文件/依赖/网络」的 Python 执行工具增加一个 `monty` 运行时，作为现有 `executor` 的快速路径，而不是新的一套安全模型。

- 路由规则参考现有 `auto` 后端的既有原则：**显式选择不静默降级**。工具声明 `runtime=monty` 时，若代码需要挂载/网络/第三方包，应显式失败或由调用方改选容器，不允许「悄悄换弱隔离」。
- 实现位置二选一：
  - 在 `rust-executor` 内增加 Monty 后端，复用现有协议、超时、事件与审计；
  - 或在后端用 `pydantic-monty` 独立 worker 执行，绕过容器但保留 `ExecutorClient` 的返回结构。
  两者都要求结果结构（stdout/exit code/错误类型）与现有 `ExecutionResult` 对齐。
- 无文件系统能力意味着没有 `artifacts`；如产物是必需的，继续走容器。

### 4.4 方案 C：把设计思想内化到现有执行器与审批

这部分不依赖引入 Monty 依赖，可以独立做：

1. **软硬结合的 resource limits。** 现有 cgroup/Job Object 是硬上限，可继续作为兜底；在可控路径上增加协作式检查点，让错误从「容器被杀死」变成可解释的 `TimeoutError`/`MemoryError`。
2. **能力清单（capability manifest）。** 每个 executor 工具显式列出它被授予的能力（挂载目录、网络模式、宿主函数），审查者不必读完整工具实现就能判断最小权限是否成立。
3. **暂停点下沉。** 现有 HITL 已有 DB 检查点，未来可把「代码执行中的单次工具调用」也建模成可暂停事件，而不是把整段代码当成不可分割的一次 tool call。
4. **快照可信边界。** 如果将来持久化任何执行状态，沿用 Monty 文档的态度：版本化、签名/MAC、TTL、只在可信存储恢复，恢复前校验。

## 5. 安全与治理分析

| 威胁 | 是否被 Monty 解决 | 落点 |
| --- | --- | --- |
| 模型代码读任意文件 / 开网络 / 起进程 | 是（默认不存在这些能力） | 不配置挂载/宿主函数时天然成立 |
| 模型代码通过工具参数越权（如 `read_file('/etc/passwd')`） | **否** | 宿主函数必须窄接口、校验参数；优先复用已有受控工具与挂载 |
| 绕过策略/审批/审计/配额 | **否**（取决于宿主函数实现） | 宿主函数只调 ToolGateway，不直连执行器/文件系统 |
| 耗尽内存/CPU/挂死 | 部分（软上限 + 宿主硬兜底） | 每个 session 设上限；池级 `request_timeout`；并发配额 |
| 解释器/解析器 bug 逃逸 | 否（只能降低攻击面） | 跑在独立 worker 子进程；高风险任务继续用容器 |
| 快照被篡改/不兼容 | 否（文档明确交给调用方） | 不持久化；若持久化则签名、版本校验、TTL、租户隔离 |
| 跨租户状态泄漏 | 否 | 每 session 独立；worker 回收；不共享解释器状态 |
| 输出过大/注入后续上下文 | 否 | 沿用现有输出字节上限与工具结果旁路 |

**必须坚持的原则：**

1. Code Mode 只能暴露该 Agent 本来就被允许的工具；它不创造新权限，也不放宽审批。
2. 出现「需要审批」或「Monty 子集不支持」时，失败要**显式**，不能静默降级或静默跳过。
3. 高风险/依赖型任务默认继续走容器执行器；Monty 是附加选项，不是替代默认隔离。
4. 每次宿主函数调用都产生与普通 tool call 等价的审计记录（run id、代码哈希、工具名、参数、结果状态），保留现有脱敏与留存策略。
5. 数据出境仍由现有 `data_egress` 检查约束，不因执行形态变化而放行。

## 6. 落地计划与验证

### Phase 0：验证（1–2 周）

- 用代表性任务（数据清洗、聚合、调 2–3 个工具、错误处理）测 Monty 子集覆盖率与失败模式；
- 确认部署形态：Python 包版本、worker 子进程在 Linux/Windows 与当前后端镜像中的可用性、内存基线；
- 基准：对比「多轮 JSON tool call」与「Code Mode」的延迟、token、轮次；对比纯计算走容器 vs Monty 的延迟；
- 产出：Go/No-Go 与配置清单。

### Phase 1：Code Mode MVP（默认关闭）

- 开关 + 只读/幂等工具白名单；
- 每个宿主函数经 ToolGateway；资源上限与超时；
- 事件与审计复用现有协议；输出截断；
- 审批工具不在白名单内（明确报错并引导回退）；
- 回归测试：策略拒绝、超时、内存上限、并发、结果截断、审计完整性。

**验收指标：** 在选定场景下减少模型往返轮次且不增加越权调用；所有宿主调用均可在审计里还原；超限时错误可解释、无残留 worker。

### Phase 2：写工具与审批

- 在 Phase 1 稳定的前提下接入写工具；
- 评估审批感知的挂起/恢复（v2），先做单级审批，再做多级与过期；
- 若要持久化快照，先补签名/版本/清理策略。

### Phase 3：轻量执行后端

- 为纯计算 Python 工具增加 `monty` 运行时并明确不回退；
- 与现有 `ExecutorClient` 结果模型对齐；
- 观察线上延迟与错误率，再决定是否作为 `auto` 的一档。

### 观测与回退

- 指标：code-mode 使用率、宿主调用数、超限次数、平均轮次、每个 session 的 token/延迟；
- 每阶段均有独立开关，可一键关闭回退到普通 tool call；
- 先内部/单租户灰度，再扩大。

## 7. 未决问题

1. Monty 的 Python 子集能否覆盖 Prism 目标场景（尤其常见数据/表格/文本处理）？需要在 Phase 0 用真实样本评估，而不是只看文档。
2. 后端镜像内如何分发 Monty worker：Python 包、Rust crate 还是独立二进制？Windows 开发环境与 Linux 部署环境是否一致？
3. Code Mode 的工具表示用通用 `call_tool` 还是生成类型化包装？生成包装的维护成本与提示长度收益如何权衡。
4. 审批感知的挂起/恢复是否值得做，还是保持「审批工具不进入 Code Mode」的简单规则长期足够？
5. 是否需要持久化会话快照？若需要，签名、版本升级与存储/清理由谁负责。
6. 与现有工具目录（tool catalog）/ 渐进式工具加载如何配合，避免 Code Mode 绕过按需加载带来的提示膨胀。

## 参考

- Monty 仓库：<https://github.com/pydantic/monty>
- 文档入口：<https://pydantic.dev/docs/monty/>
- 安全模型：<https://raw.githubusercontent.com/pydantic/monty/main/docs/security/architecture.md>
- 资源上限：<https://raw.githubusercontent.com/pydantic/monty/main/docs/resource-limits.md>
- Python 子集：<https://raw.githubusercontent.com/pydantic/monty/main/docs/limitations/index.md>
- 宿主函数：<https://raw.githubusercontent.com/pydantic/monty/main/docs/host-functions.md>
- 快照：<https://raw.githubusercontent.com/pydantic/monty/main/docs/snapshots.md>
- Prism 现有实现：`backend/app/services/tooling/core/executor.py`、`backend/app/services/tooling/core/gateway.py`、`backend/app/services/execution/executor_client.py`、`backend/app/services/governance/approvals.py`、`rust-executor/README.md`
