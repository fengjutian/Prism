# 插件化工具协议（本地插件目录）

> 对标对象：Octop `infra/agents/plugins`（33 文件）+ `bundled/`（26 个内置插件）
> 状态：**已实现**（协议 + 发现 + 执行；不含市场与上传）

## 1. 问题

工具的**执行实现**写死在代码里。`backend/app/services/tooling/tool_executor.py:53` 是这样一张表：

```python
BUILTIN_IMPLEMENTATIONS: dict[str, BuiltinImplementation] = {
    "echo": _echo,
    "current_time": _current_time,
}
```

名字不在这张表里，就**没有执行能力**——`POST /tools` 注册一个新名字，`_execute_builtin`
会直接报「工具 X 没有可用的内置实现」（`tool_executor.py:88`）。

于是每加一个工具都要改代码、提一次发布。这带来三个具体麻烦：

- **想加一个工具的人必须会写后端并走发布流程**，工具生态无法扩展；
- **能力与治理是拧着的**：新工具想复用 Schema 校验、策略、审计、HITL，
  就必须把实现塞进 `tool_executor.py`，和治理链长在一起；
- **和上游的差距被锁死在实现层**。Octop 的插件系统是 33 个文件，
  而它的「专家市场」「技能包」「团队协作」全都建立在「可发现的可执行单元」这个抽象之上。
  我们没有这个抽象，这几项就都得从零造一遍执行器。

## 2. 根因

不是「缺一个插件市场」，而是**缺一个"可发现的可执行单元"的协议**。

现有的两条扩展路径各有明确的、且是刻意为之的边界：

| 路径 | 边界 | 为什么不通用 |
|---|---|---|
| `mcp` | 服务器**只能**由运维通过 `MCP_SERVERS` 环境变量声明，数据库里只存服务器名 | 面向外部 MCP 服务器；运维要手写环境变量，平台不会自动发现 |
| `executor` | 容器里跑**命令**，命令来自模型参数 | 面向不可信代码；重（要 Docker），且语义是"执行命令"而不是"调用函数" |

所以缺的是第三条路径：**本地目录里放一个目录就有工具**，轻量、进程隔离、
声明式自带 Schema 与权限，并且**完整复用现有治理链**。

## 3. 方案

### 3.1 目录约定

每个插件是一个子目录，里面放一份清单 `plugin.json` 和它的实现：

```text
backend/plugins/
  word_count/
    plugin.json
    main.py
```

清单字段：

| 字段 | 必填 | 说明 |
|---|---|---|
| `name` | ✅ | 工具名，须匹配 `^[a-z][a-z0-9_.-]{1,63}$`（与 `dto.py` 的 `TOOL_NAME_PATTERN` 一致） |
| `description` | | 给模型看的说明，≤2000 字 |
| `version` | | 插件版本，仅用于展示 |
| `input_schema` | ✅ | JSON Schema；注册后作为工具契约 |
| `permissions` | | 权限标签，如 `["read:text"]` |
| `timeout_seconds` | | 默认 10，上限 60（与 `ToolCreate` 一致） |
| `read_only` | | 只读工具在 ask / plan 模式下也可见 |
| `requires_approval` | | 每次调用前需人工确认（HITL） |
| `command` | ✅ | argv 列表，不经 shell；相对路径相对于插件目录解析 |

### 3.2 调用协议

一次调用起一个独立进程，stdin 收一行 JSON、stdout 回一行 JSON：

```json
// 写入插件 stdin
{"arguments": {"text": "你好"}}
```

```json
// 插件 stdout
{"ok": true, "result": {"chars": 2, "lines": 1}}
```

失败时 `{"ok": false, "error": "..."}`，平台转成 `tool_execution_failed`。

### 3.3 安全边界（最重要的一条）

**插件目录只能由运维放东西，平台没有"安装插件"的 API。**

理由和 MCP 完全一样（见 `README.md`「为什么命令行只能放环境变量」）：一条 `command`
就是一次任意进程启动。如果允许通过 API 写入插件路径或命令行，
拿到 `write:tools` 的管理员就等于拿到任意代码执行。

因此：

- 插件清单里的 `command` 属于**运维配置**，和 `MCP_SERVERS` 同一信任级别；
- 数据库里的 `ToolDefinition.config` **只存插件名**（`{"plugin": "word_count"}`），
  不存命令行、不存路径；
- 执行时按名字去已发现的插件里找，找不到就失败——和 `config.server` 必须在
  `settings.mcp_servers` 里是同一条规则；
- 插件进程**拿不到主进程的环境变量**：平台不把 `os.environ` 传给子进程，
  清单里也**不允许**声明 `env`。

隔离级别是**进程隔离**，不是容器隔离：插件崩了不影响主进程，但插件仍以宿主用户身份运行、
能读文件、能联网。需要更强隔离的场景用 `execution_type=executor`。

### 3.4 治理链不变

插件注册后就是**普通工具**，不享受任何豁免：

```text
Tool Registry → JSON Schema → Policy Engine（默认拒绝）→ Audit → Execution
```

- Schema 用清单里的 `input_schema`，参数不合规直接 422；
- 默认拒绝，必须显式加 allow 规则才能调用；
- 每次调用照旧写 `ToolInvocation` 与 `AuditLog`；
- `requires_approval` 的插件照旧走 HITL 挂起与检查点续跑。

### 3.5 配置

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `PLUGIN_DIR` | `backend/plugins` | 插件根目录。放进去的子目录会被发现成工具 |
| `PLUGIN_MAX_OUTPUT_BYTES` | 65536 | 插件返回值的大小上限，超了直接失败 |

### 3.6 接口

| 接口 | 权限 | 说明 |
|---|---|---|
| `GET /api/v1/tools/plugins` | `read:tools` | 列出已发现的插件，标注是否已在本租户注册 |
| `POST /api/v1/tools/plugins/{name}/register` | `write:tools` | 把插件注册进**当前租户**的工具表 |

注册是**显式**的：管理员决定哪个租户能用哪个插件。注册后仍需加 allow 规则。

## 4. 边界与已知限制

**不做什么**

- **不做插件市场、上传、在线安装、签名校验、版本升级**——那些属于内容运营体系，
  不是平台内核（见 [octop-feature-inventory.md](octop-feature-inventory.md) §16 第四层）；
- **不做租户级插件隔离**：插件目录是全局的，区别只在哪个租户注册了它；
- **不做热重载**：插件的发现是**每次调用现扫目录**，改了插件文件下一次调用就生效，
  但**已注册的 `ToolDefinition` 不会自动更新**——改了清单要重新注册；
- **不做进程池**：每次调用一个新进程，插件之间与调用之间不共享状态。
  这是有意的：少一个状态来源，少一类"上次调用污染这次"的 bug；
- **不做插件之间的依赖、编排、组合**；
- **不做容器级隔离**（要隔离用 `executor`）。

**已知限制**

- 扫描目录是**每次现扫**：插件目录里有几十个子目录时是毫秒级开销；
  插件数量上千时需要加缓存（当前不假设这个规模）；
- 插件 stdout 只允许一行 JSON；多行输出会被当成协议错误（日志请写 stderr）；
- 插件返回值的大小上限是 `PLUGIN_MAX_OUTPUT_BYTES`（默认 64 KB），超了直接失败；
  没超上限但仍然很大的结果会走既有的旁路机制
  （见 [tool-result-offload.md](tool-result-offload.md)）；
- 插件以宿主用户权限运行，能读插件目录之外的文件。

## 5. 实现位置

| 关注点 | 位置 |
|---|---|
| 发现 / 清单校验 / 子进程执行 | `backend/app/services/plugins.py` |
| 执行分支 | `backend/app/services/tooling/tool_executor.py`（`execution_type == "plugin"`） |
| 接口 | `backend/app/api/tool_routes.py` |
| 示例插件 | `backend/plugins/word_count/` |
| 前端 | `frontend/src/features/tools/ToolsPanel.tsx`（工具面板的「插件」分区） |

## 6. 测试

- 清单校验：缺 `name` / 非法工具名 / `input_schema` 不合法 / `command` 不是列表 → 拒绝该插件；
- 发现：目录不存在返回空列表；坏插件被跳过且不影响好插件；
- 执行：正常返回；插件返回 `ok:false` → `tool_execution_failed`；插件超时 → `tool_timeout`；
  插件吐非 JSON → `tool_execution_failed`；
- 治理链：插件工具**默认被策略拒绝**（和内建工具一样）；
  参数不合 schema → 422；`requires_approval` → 挂起等待人工批准；
- 注册：`POST /tools/plugins/{name}/register` 在当前租户建出工具；
  重复注册 → 409；未注册时列表里 `installed=false`；
- 越权：viewer 注册插件 → 403；跨租户看不到对方的注册。
