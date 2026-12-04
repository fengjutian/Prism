# 插件化工具协议（本地插件目录）

> 对标对象：Octop `infra/agents/plugins`（33 文件）+ `bundled/`（26 个内置插件）
> 状态：**已实现**（协议 v2 + 发现 + 执行 + 市场 + 版本升级 + 每 Agent 配置
> + 主题渲染宿主）；`kind=hook` 只有清单校验与契约，执行未做（见 §4）。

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

清单字段（v2；`name` 是 v1 的叫法，保留兼容，与 `id` 同时出现时必须一致）：

| 字段 | 必填 | 说明 |
|---|---|---|
| `id` / `name` | ✅ | 工具名，须匹配 `^[a-z][a-z0-9_.-]{1,63}$`（与 `dto.py` 的 `TOOL_NAME_PATTERN` 一致） |
| `kind` | | `tool`（默认）/ `skill` / `hook`，见 §3.9 |
| `description` | | 给模型看的说明，≤2000 字 |
| `version` | | `X.Y.Z`；缺省 `0.0.0`。只接受三段数字——宽松解析会带来「1.2 与 1.2.0 相等吗」这种没有答案的问题 |
| `input_schema` | `kind=tool` 必填 | JSON Schema；注册后作为工具契约 |
| `permissions` | | 权限标签，如 `["read:text"]` |
| `timeout_seconds` | | 默认 10，上限 60（与 `ToolCreate` 一致） |
| `read_only` | | 只读工具在 ask / plan 模式下也可见 |
| `requires_approval` | | 每次调用前需人工确认（HITL） |
| `command` | `kind=tool` 必填 | argv 列表，不经 shell；相对路径相对于插件目录解析 |
| `entry` | `kind=hook` 必填 | 相对插件目录的 Python 入口；文件必须存在 |
| `config_fields` | | **每 Agent 配置**的字段声明，见 §3.10 |
| `icon` | | 展示用图标（emoji 或单字符），≤2048 字 |
| `group` | | 展示用分组 slug：小写字母/数字/`-`，≤64 字 |
| `ui.renderer` | | 前端内置渲染器名，白名单：`json` / `table` / `keyvalue` / `text` |
| `ui.entry` | | 插件自带前端的入口（相对路径，文件必须存在）；与 `renderer` 二选一，写了它 `renderer` 不再后端校验 |
| `market` | | **市场元数据**（`title` / `author` / `category` / `tags` / `icon` / `summary`），只用于市场展示 |

清单里**不允许**声明 `env`（见 §3.3）。路径类字段（`entry`、`ui.entry`）统一按
`_safe_relative_path` 校验：拒绝绝对路径、盘符与 `..`，否则读写会跑出插件目录。

### 3.2 调用协议

一次调用起一个独立进程，stdin 收一行 JSON、stdout 回一行 JSON：

```json
// 写入插件 stdin
{"arguments": {"text": "你好"}, "config": {"count_cjk_as_words": true},
 "plugin": "word_count", "version": "1.1.0", "agent_id": "agt_..."}
```

```json
// 插件 stdout
{"ok": true, "result": {"chars": 2, "lines": 1}}
```

失败时 `{"ok": false, "error": "..."}`，平台转成 `tool_execution_failed`。

`arguments` 是**模型给的**调用参数，过 `input_schema` 校验；`config` 是**人填的**
每 Agent 配置（§3.10），不经过 Schema，模型看不到也改不了。两者放在同一个信封里，
但语义不能混用。老插件只读 `arguments`，多出来的键不影响它。

### 3.3 安全边界（最重要的一条）

**插件目录里的 `command` 是运维配置；只有平台超管能把插件装进来。**

理由和 MCP 一样（见 `README.md`「为什么命令行只能放环境变量」）：一条 `command`
就是一次任意进程启动。如果**租户管理员**能通过 API 写入插件路径或命令行，
拿到 `write:tools` 的管理员就等于拿到任意代码执行——而 `write:tools` 是
**租户级**权限，平台上的每个租户管理员都有。

因此信任级别被拆成两半：

| 动作 | 谁能做 | 为什么 |
|---|---|---|
| 浏览市场（搜索、详情） | 任何有 `read:tools` 的人 | 看市场不影响能不能执行里面的东西 |
| 注册插件进本租户的工具表 | `write:tools`（租户管理员） | 注册只是让它出现在工具表里，仍要显式加 allow 规则 |
| **安装 / 卸载 / 上传插件包** | **平台超管**（`is_platform_admin`） | 装进来就是宿主上的任意代码执行 |

平台超管不是角色，是**单独授予的标记**（`api_keys.is_platform_admin`），
不能通过 API 授予，只能由引导流程或运维直接改库——它本来就是能改代码、
能部署的那一层人。所以「安装 API 存在」不构成提权。

落地时这几条约束都保持：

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
| `GET /api/v1/tools/plugins/market` | `read:tools` | 浏览插件市场（支持 `q` 关键词、`category` 分类） |
| `GET /api/v1/tools/plugins/market/{id}` | `read:tools` | 市场条目详情 |
| `POST /api/v1/tools/plugins/market/{id}/install` | **平台超管** | 把市场条目装进插件目录 |
| `DELETE /api/v1/tools/plugins/market/{id}` | **平台超管** | 从插件目录卸载 |
| `POST /api/v1/tools/plugins/market/upload` | **平台超管** | 上传 zip 插件包到市场 |

注册是**显式**的：管理员决定哪个租户能用哪个插件。注册后仍需加 allow 规则。

### 3.7 插件市场

市场是**运维投放的目录**（默认 `backend/market/plugins`，可用 `PLUGIN_MARKET_DIR` 改），
不是一个数据库表：市场的真相就是「运维放了哪些插件包」，放在文件系统里最省心，
也让「市场条目 == 插件目录里的一个子目录」一眼可见。

每个条目是一个子目录，里面是 `plugin.json`（含可选的 `market` 元数据段）和插件实现。
**目录名必须与清单里的 `name` 一致**，否则该条目被跳过——安装时目录名就是工具名，
两者不一致会让「市场里叫 A、装上叫 B」这种错位发生。

流程：

```text
运维把插件包放进市场目录（或平台超管上传 zip）
  → GET /tools/plugins/market 浏览、搜索
  → POST /tools/plugins/market/{id}/install 复制进插件目录
  → POST /tools/plugins/{name}/register 注册进租户工具表
  → 加 allow 规则后即可调用
```

安装是**复制**而不是软链：插件目录是执行目录，软链会让「条目被删了但工具还注册着」
这种状态变得无法察觉。

上传的 zip 逐个成员校验路径（`safe_relative_path`）——`zipfile.extractall` 的
zip-slip 漏洞会把 `../../` 写到市场目录外面去；符号链接一律拒绝。

### 3.8 UI 渲染宿主

插件的返回值可以声明用哪种内置渲染器画出来：

```json
{ "name": "word_count", "ui": { "renderer": "table" } }
```

白名单只有四个：`json`（默认）、`table`、`keyvalue`、`text`。
**白名单式**是刻意的：插件自带前端代码需要 iframe + sandbox，而本项目前端
还没有那套设施（见 §4）。写了白名单外的渲染器名**不废掉这个插件**——
渲染器是展示层的事，工具能执行比画得好看重要；降级成默认渲染器并记一条日志。

渲染器名在**注册**时写进 `ToolDefinition.config`（`{"plugin": ..., "renderer": ...}`），
运行时随工具结果一起发到前端（`tool.result` 事件的 `renderer` 字段）。
存它不削弱 §3.3 的边界——它既不是路径也不是命令。

## 4. 边界与已知限制

**不做什么**

- **不做签名校验、在线商店、版本升级**——市场是运维自己维护的目录，
  没有第三方来源，也就没有供应链问题；
- **不做租户级插件隔离**：插件目录是全局的，区别只在哪个租户注册了它；
- **不做热重载**：插件的发现是**每次调用现扫目录**，改了插件文件下一次调用就生效，
  但**已注册的 `ToolDefinition` 不会自动更新**——改了清单要重新注册；
- **不做进程池**：每次调用一个新进程，插件之间与调用之间不共享状态。
  这是有意的：少一个状态来源，少一类"上次调用污染这次"的 bug；
- **不做插件之间的依赖、编排、组合**；
- **不做容器级隔离**（要隔离用 `executor`）；
- **不做自带前端代码的插件**：渲染器只能是白名单里的四个内置实现，
  没有 iframe / sandbox。

**已知限制**

- 扫描目录是**每次现扫**：插件目录里有几十个子目录时是毫秒级开销；
  插件数量上千时需要加缓存（当前不假设这个规模）；
- 插件 stdout 只允许一行 JSON；多行输出会被当成协议错误（日志请写 stderr）；
- 插件返回值的大小上限是 `PLUGIN_MAX_OUTPUT_BYTES`（默认 64 KB），超了直接失败；
  没超上限但仍然很大的结果会走既有的旁路机制
  （见 [tool-result-offload.md](tool-result-offload.md)）；
- 插件以宿主用户权限运行，能读插件目录之外的文件；
- 卸载插件**不会**自动摘掉各租户里已注册的 `ToolDefinition`——那些工具会
  在调用时报「插件不在目录里」。摘引用是跨租户操作，留在工具治理里做。

## 5. 实现位置

| 关注点 | 位置 |
|---|---|
| 发现 / 清单校验 / 子进程执行 | `backend/app/services/integrations/plugins.py` |
| 市场（浏览 / 安装 / 卸载 / 上传） | `backend/app/services/integrations/plugin_market.py` |
| 执行分支 | `backend/app/services/tooling/tool_executor.py`（`execution_type == "plugin"`） |
| 接口 | `backend/app/api/v1/tools/plugins.py`、`backend/app/api/v1/tools/plugin_market.py` |
| 包上传（multipart，依赖缺失时降级 501） | `backend/app/api/v1/tools/plugin_market_upload.py` |
| 示例插件 | `backend/plugins/word_count/` |
| 前端 | `frontend/src/features/tools/ToolsPanel.tsx`（工具面板的「插件」分区） |
| 前端渲染宿主 | `frontend/src/features/chat/messages/toolRenderers.tsx` |

## 6. 测试

- 清单校验：缺 `name` / 非法工具名 / `input_schema` 不合法 / `command` 不是列表 → 拒绝该插件；
- 发现：目录不存在返回空列表；坏插件被跳过且不影响好插件；
- 执行：正常返回；插件返回 `ok:false` → `tool_execution_failed`；插件超时 → `tool_timeout`；
  插件吐非 JSON → `tool_execution_failed`；
- 治理链：插件工具**默认被策略拒绝**（和内建工具一样）；
  参数不合 schema → 422；`requires_approval` → 挂起等待人工批准；
- 注册：`POST /tools/plugins/{name}/register` 在当前租户建出工具；
  重复注册 → 409；未注册时列表里 `installed=false`；
- 越权：viewer 注册插件 → 403；跨租户看不到对方的注册；
- 渲染器：清单里写未知 `ui.renderer` → 插件仍可用，渲染器降级为默认；
- 市场：目录里放条目 → 能浏览、按关键词/分类过滤；租户管理员安装 → 403；
  平台超管安装 → 装上并能被插件目录发现；重复安装 → 409；卸载后目录消失；
  上传 zip → 进市场；zip-slip（`../../evil.txt`）→ 422 且目录外没有文件被写出来。

