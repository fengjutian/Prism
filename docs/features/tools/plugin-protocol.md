# 插件化工具协议（本地插件目录）

> 对标对象：Octop `infra/agents/plugins`（33 文件）+ `bundled/`（26 个内置插件）
> 状态：**已实现**（协议 v2 + 三种 kind + 市场与版本升级 + 每 Agent 配置
> + 插件自带前端 + 钩子运行时；内置供给 23 个）
>
> **v3 正在设计**：以 Dify 插件为蓝本的多组件包、长驻运行时与 SDK，见
> [plugin-platform-v3.md](plugin-platform-v3.md)。本文档继续描述 v2，v3 实施期间两条路径共存。

## 1. 问题

工具的**执行实现**写死在代码里。`backend/app/services/tooling/core/executor.py:53` 是这样一张表：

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
| `apps` | | 侧栏应用列表（`id` / `name` / `labels` / `entry` / `permission` / `order`），见 §3.8（c） |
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
| `POST /api/v1/tools/plugins/{name}/register` | `write:tools` | 把插件注册进**当前租户**的工具表（仅 `kind=tool`） |
| `POST /api/v1/tools/plugins/{name}/skills/import` | `write:tools` | 把 `kind=skill` 插件的技能导进当前租户技能库 |
| `GET /api/v1/tools/plugins/hooks` | `read:tools` | 已启用的钩子 + 宿主上可用的钩子插件 |
| `PUT /api/v1/tools/plugins/{name}/hook` | `write:tools` | 启用钩子（可按事件订阅） |
| `DELETE /api/v1/tools/plugins/{name}/hook` | `write:tools` | 停用钩子 |
| `GET /api/v1/tools/plugins/{name}/ui/{path}` | `read:tools` | 取插件自带前端的一个文件（只出 `ui/` 子树） |
| `GET /api/v1/tools/plugins/{name}/config` | `read:tools` | 读某个 Agent 在这个插件上的配置（`agent_id` 必填） |
| `PUT /api/v1/tools/plugins/{name}/config` | `write:tools` | 覆盖某个 Agent 在这个插件上的配置 |
| `DELETE /api/v1/tools/plugins/{name}/config` | `write:tools` | 删掉配置，回到清单默认值 |
| `GET /api/v1/tools/plugins/market` | `read:tools` | 浏览插件市场（支持 `q` 关键词、`category` 分类） |
| `GET /api/v1/tools/plugins/market/{id}` | `read:tools` | 市场条目详情（含 `installed_version` / `upgrade_available`） |
| `POST /api/v1/tools/plugins/market/{id}/install` | **平台超管** | 把市场条目装进插件目录 |
| `POST /api/v1/tools/plugins/market/{id}/upgrade` | **平台超管** | 换成市场版本（`allow_downgrade` 显式开降级） |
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
  → 之后市场有了新版本：POST /tools/plugins/market/{id}/upgrade
```

安装是**复制**而不是软链：插件目录是执行目录，软链会让「条目被删了但工具还注册着」
这种状态变得无法察觉。

上传的 zip 逐个成员校验路径（`safe_relative_path`）——`zipfile.extractall` 的
zip-slip 漏洞会把 `../../` 写到市场目录外面去；符号链接一律拒绝。

### 3.8 UI 渲染宿主

插件有两种画法，按能力从低到高：

**（a）内置渲染器**——返回值声明用哪种内置渲染器画：

```json
{ "name": "word_count", "ui": { "renderer": "table" } }
```

白名单只有四个：`json`（默认）、`table`、`keyvalue`、`text`。写了白名单外的
名字**不废掉这个插件**——渲染器是展示层的事，工具能执行比画得好看重要；
降级成默认渲染器并记一条日志。

渲染器名在**注册**时写进 `ToolDefinition.config`（`{"plugin": ..., "renderer": ...}`），
运行时随工具结果一起发到前端（`tool.result` 事件的 `renderer` 字段）。
存它不削弱 §3.3 的边界——它既不是路径也不是命令。

**（b）插件自带前端**——清单里给 `ui.entry`（必须在 `ui/` 子树下）：

```json
{ "name": "weather_card", "ui": { "entry": "ui/dist/index.js" } }
```

前端按下面的链路加载它：

```text
GET /api/v1/tools/plugins/{name}/ui/ui/dist/index.js   （read:tools，带 token 的 fetch）
  → 取回源码 → 以 blob 形式 import()
  → 模块默认导出 setup(host)，在 setup 里 host.registerRenderer(name, Component)
  → 工具结果的 renderer 命中这个名字时，用插件组件画；抛错由 error boundary 退回 JSON
```

自带前端的插件，工具结果里的 `renderer` 是**空串**（注册时只存 `ui_entry`）：前端按
**工具名**兜底去查插件注册的渲染器，所以约定 **渲染器名 = 插件名**；没有同名渲染器时
仍退回内置渲染器。另注意 `host.jsx` 是 `react/jsx-runtime` 的 `jsx(type, props, key)`，
children 要放进 `props.children`——第三个参数是 key，不是 children。

`setup(host)` 拿到的 `host`：

| 字段 | 说明 |
|---|---|
| `React` / `ReactDOM` / `jsx` / `jsxs` / `Fragment` | 宿主提供的 React，插件不要自带副本 |
| `registerRenderer(name, component)` | 注册渲染器；名字按插件命名空间隔离，两个插件可以重名 |
| `plugin` / `version` | 当前插件标识 |

同样的对象也挂在全局：`window.__OAOS_REACT__`、`__OAOS_REACT_DOM__`、`__OAOS_JSX__`。

**这个模型是「宿主内 ESM」，不是沙箱。** 插件 JS 与仪表盘同源同进程、共用 React 树，
能读到页面里的一切。装插件本来就是平台超管把任意代码放到宿主上（§3.3），
所以这里不假装隔离；能守的是三件事：

- 资源只从 `ui/` 子树出，且只出白名单类型（`.js/.mjs/.css/.json/.map/.svg/图片/woff2`），
  `main.py` 与清单不会被当成静态文件下载；
- 模块必须是**单文件 ESM**：blob 没有基址，相对 `import` 会直接失败；
  样式请内联，或在组件里用 `style`；
- 渲染失败只影响那一个结果块（`PluginUiBoundary` 退回 JSON），不会白屏整段对话。

**（c）侧栏应用**——清单顶层 `apps` 声明独立的侧栏页面：

```json
{
  "apps": [
    {
      "id": "dashboard",
      "name": "Dashboard",
      "labels": { "zh": "仪表盘", "en": "Dashboard" },
      "entry": "ui/app/index.js",
      "permission": "read"
    }
  ]
}
```

| 字段 | 说明 |
|---|---|
| `id` | 必须匹配 `^[a-z0-9][a-z0-9_-]{0,47}$`，插件内唯一 |
| `name` / `labels` | 导航显示名；`labels` 按语言覆盖，缺省回退 `name` |
| `description` / `icon` | 展示用，分别限 200 / 64 字符 |
| `entry` | 必须在 `ui/` 子树下、文件存在，且不超过 4 MB（`MAX_APP_ENTRY_BYTES`） |
| `mode` | 只支持 `esm`（缺省即 `esm`）；`iframe` 或远程地址直接判清单不合法 |
| `permission` | 平台权限点（默认 `read`）；无权用户既看不到导航项，也拿不到元数据 |
| `order` | 排序，缺省 100 |

接口：`GET /api/v1/tools/plugins/apps` 返回当前用户可见的应用；
`GET /api/v1/tools/plugins` 里的 `apps` 也按同一规则过滤。
`entry_url` 是相对 API 前缀的同源路径（`/tools/plugins/{plugin}/ui/...`），
前端用带 token 的 `fetch` 取源码、以 blob `import()`；模块必须**默认导出 React 组件**
（或导出 `App`），组件收到宿主传入的 `React` / `ReactDOM` / `jsx` / `jsxs` /
`Fragment` / `apiBase` / `request`。路由为 `/plugin-app/{plugin}/{app}`，
导航分组为「插件应用」。

安全边界与工具渲染相同：不加载远程脚本或 iframe、不信任清单里的绝对路径，
单入口 4 MB 上限，静态资源仍只从 `ui/` 子树、按文件类型白名单输出。
侧栏应用与工具渲染一样是**宿主内 ESM，不是沙箱**；权限点只控制可见性，不提供代码隔离。

### 3.9 扩展点种类（`kind`）

一个插件可以贡献三种东西之一。清单里写 `kind`，缺省 `tool`：

| `kind` | 插件提供什么 | 落到哪里 | 状态 |
|---|---|---|---|
| `tool` | 一个可调用工具（`command` + `input_schema`） | 租户工具表（注册后） | ✅ |
| `skill` | `skills/<name>/SKILL.md` | 租户技能库（导入后） | ✅ |
| `hook` | `entry` 指定的 Python 入口，在工具调用前后被调用 | 租户级启用记录 | ✅（见 [plugin-hooks.md](plugin-hooks.md)） |

**`skill` 为什么是「导入」而不是「安装」**：装插件是**宿主动作**（平台超管），
技能是**租户内容**。平台超管把一个插件放到宿主上，不等于每个租户都愿意接受
它带来的提示词。所以流程是：

```text
平台超管安装插件 → 租户管理员 POST /tools/plugins/{name}/skills/import
  → 每个 SKILL.md 变成一行 Skill（enabled=false，来源 plugin:<name>）
  → 和手工建的技能完全一样：可编辑、可停用、可挂到 Agent 上
```

导入默认停用：技能会进 system prompt，没人读过内容之前不该改变 Agent 行为。
同一个插件重复导入会**覆盖自己上次导入的那份**（插件升级后技能跟着更新）；
同名技能来自别处（手工建的、别的插件）则 409，不覆盖别人的内容。

**`hook` 为什么还没接**：我们的插件是**子进程**，一个事件一次调用就是一次进程启动。
在把「哪些事件值得付这个代价」「事件能不能改payload / 能不能否决」定清楚之前，
先只把清单与校验做出来（`kind: hook` + `entry` 必须存在），不做半生效的运行时。
这是有意的取舍，不是遗漏。

### 3.10 每 Agent 配置（`config_fields`）

插件可以声明「每个 Agent 各自填什么」。值存在 `agent_tool_configs` 表里，
**不是**工具调用参数：模型看不到、`input_schema` 也不校验它。

```json
"config_fields": [
  {"name": "count_cjk_as_words", "type": "boolean", "label": "把单个汉字也算成一个词",
   "default": false},
  {"name": "tone", "type": "select", "options": ["plain", "formal"], "default": "plain"},
  {"name": "prefix", "type": "text", "max_length": 20},
  {"name": "limit", "type": "number", "default": 10}
]
```

| 字段 | 说明 |
|---|---|
| `name` | `^[A-Za-z][A-Za-z0-9_-]{0,31}$`，一个插件内不重复 |
| `type` | `text` / `number` / `boolean` / `select`，只有这四种 |
| `label` | 表单标签，≤120 字 |
| `required` | 必填项缺失时保存直接 422 |
| `default` | 缺省值；`select` 的默认值必须在 `options` 里 |
| `options` | 仅 `select`：非空字符串数组，≤50 个 |
| `max_length` | 仅 `text`：1–2000，默认 2000 |

为什么不做自由 JSON：配置会随**每次**调用发给一个子进程，形状不固定就没有
「这个值能不能写进数据库」的判断，最后变成插件自己解析、自己报错。

校验规则：未知字段 422（多半是前端缓存了旧表单，悄悄丢掉会让人以为值生效了）、
必填缺失 422、类型不符 422。读取时把清单默认值合并进来——插件升级后新增带默认值的
字段，老配置不会因为少一个键就让插件拿到 `undefined`。

接口见 §3.6；值随调用下发见 §3.2 的信封 `config`。

### 3.11 版本与升级

`version` 是 `X.Y.Z`，比较用三元组而不是字符串：字符串比较会把 `1.10.0` 判成
比 `1.9.0` 旧。

市场条目会带上 `installed_version` 与 `upgrade_available`；升级走
`POST /tools/plugins/market/{id}/upgrade`（平台超管）：

- 没装过 → 404（升级不是安装）；
- 市场版本 == 已装版本 → 409，别让「点了一下没反应」变成常态；
- 市场版本更旧 → 409，只有显式 `allow_downgrade=true` 才换——自动降级会把
  「运维回滚了市场」变成「所有实例静默变旧」；
- 换的时候先复制到同目录的临时目录、再整体换位，中途失败旧版本还在。

升级**不改**各租户已注册的 `ToolDefinition`：工具行只记插件名与展示用
`renderer` / `ui_entry`，插件内部换版本对租户是透明的。反过来说，插件改了
`input_schema` 或描述，已注册的那行不会自动更新——要更新得重新注册。
这是刻意的：工具契约变更应该是一次显式动作。

### 3.12 内置供给

市场目录里随代码发布 23 个插件，覆盖三种 kind 与两种画法：

| 插件 | kind | 画法 | 说明 |
|---|---|---|---|
| `json_query` | tool | keyvalue | 点路径取 JSON 值，配置项：缺失时返回 null |
| `regex_extract` | tool | table | 正则抽取，配置项：最多返回条数 |
| `base64_codec` | tool | text | Base64 编解码 |
| `hash_text` | tool | keyvalue | SHA-256 / SHA-1 / MD5 |
| `uuid_gen` | tool | table | 批量 UUID，配置项：是否保留连字符 |
| `time_convert` | tool | keyvalue | 时间戳 / ISO 互转，配置项：默认时区偏移 |
| `csv_to_json` | tool | table | CSV → 表格行，配置项：最多行数 |
| `csv_sql` | tool | table | CSV 灌进内存 SQLite 跑只读 SELECT |
| `text_diff` | tool | text | 两段文本的 unified diff |
| `cron_describe` | tool | keyvalue | cron 的中文描述与下次运行时间 |
| `http_request` | tool | json | 白名单内的 REST 调用；写方法要显式开启，`dry_run` 只回显 |
| `webhook_send` | tool | keyvalue | 群机器人通知；URL 是人填的，私网默认拒绝 |
| `ip_calc` | tool | keyvalue | 网段计算与 IP 归属判断 |
| `url_toolkit` | tool | json | URL 解析 / query 合并 / 去跟踪参数 |
| `chart_card` | tool | **自带 ESM 界面** | 柱状图 / 折线图 / 饼图，零依赖 SVG |
| `weather_card` | tool | **自带 ESM 界面** | 有界面的插件示例（`ui/dist/index.js`） |
| `prompt_guard` | hook | —— | 执行前拦高危命令（`before_tool`） |
| `pii_redact` | hook | —— | 工具参数与结果脱敏（邮箱/手机/身份证/银行卡/密钥字段） |
| `path_guard` | hook | —— | 拦截 `.env` / `.git` / 私钥等敏感路径 |
| `writing_coach` | skill | —— | 可导入技能库的写作检查清单 |
| `code_review` | skill | —— | PR 评审：阻断项与建议项分级 |
| `sql_review` | skill | —— | SQL 与迁移：索引、锁、NULL 语义 |
| `incident_postmortem` | skill | —— | 故障复盘：时间线、根因、改进项 |

它们是**内容**而不是平台能力，但也不能没有：接口与加载器有没有做对，
只有装上真插件才看得出来。回归检查见
`backend/tests/integrations/test_builtin_plugins.py`（清单合法、脚本能跑、
UI 是单文件 ESM、技能头能解析）。设计取舍见
[plugin-expansion-plan.md](plugin-expansion-plan.md)。

## 4. 边界与已知限制

**不做什么**

- **不做签名校验、在线商店、远程目录**——市场是运维自己维护的目录，
  没有第三方来源，也就没有供应链问题（版本与升级已在本地目录内做，见 §3.11）；
- **不做租户级插件隔离**：插件目录是全局的，区别只在哪个租户注册了它；
- **不做热重载**：插件的发现是**每次调用现扫目录**，改了插件文件下一次调用就生效，
  但**已注册的 `ToolDefinition` 不会自动更新**——改了清单要重新注册；
- **不做进程池**：每次调用一个新进程，插件之间与调用之间不共享状态。
  这是有意的：少一个状态来源，少一类"上次调用污染这次"的 bug；
- **不做插件之间的依赖、编排、组合**；
- **不做容器级隔离**（要隔离用 `executor`）；
- **插件自带前端不做沙箱**：同源 ESM、共用 React 树，能力等于页面内的脚本；
  只出 `ui/` 子树的静态资源是最小代价的约束，不是隔离；
- **钩子只覆盖工具调用**（`before_tool` / `after_tool`），没有模型调用前后的事件：
  那需要能改消息与工具定义，协议还没定清楚，先不开口子。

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
| 市场（浏览 / 安装 / 升级 / 卸载 / 上传） | `backend/app/services/integrations/plugin_market.py` |
| 每 Agent 配置（校验 / 落库 / 合并默认值） | `backend/app/services/integrations/plugin_config.py` |
| `kind=skill`：把 SKILL.md 导进技能库 | `backend/app/services/integrations/plugin_skills.py` |
| `kind=hook`：事件循环与失败放行 | `backend/app/services/integrations/plugin_hooks.py` |
| 插件前端静态资源 | `backend/app/api/v1/tools/plugin_ui.py` |
| 执行分支 | `backend/app/services/tooling/core/executor.py`（`execution_type == "plugin"`） |
| 钩子调用点 | `backend/app/services/tooling/core/gateway.py` |
| 配置表 | `backend/app/models/entities.py`（`AgentToolConfig`）、`backend/alembic/versions/c4a71f9d3e28_add_agent_tool_configs.py` |
| 钩子启用表 | `backend/app/models/entities.py`（`PluginHookBinding`）、`backend/alembic/versions/e6b2c7d41f05_add_plugin_hook_bindings.py` |
| 接口 | `backend/app/api/v1/tools/plugins.py`、`plugin_config.py`、`plugin_hooks.py`、`plugin_ui.py`、`plugin_market.py` |
| 包上传（multipart，依赖缺失时降级 501） | `backend/app/api/v1/tools/plugin_market_upload.py` |
| 内置供给（市场目录） | `backend/market/plugins/`（23 个：16 工具 + 3 钩子 + 4 技能） |
| 示例插件 | `backend/plugins/word_count/` |
| 前端 | `frontend/src/features/tools/ToolsPanel.tsx`（插件分区：版本 / 升级 / 配置） |
| 前端渲染宿主 | `frontend/src/features/chat/messages/toolRenderers.tsx` |
| 插件前端加载器 / 注册表 / 错误边界 | `frontend/src/features/chat/messages/pluginUi.ts`、`PluginUiBoundary.tsx` |

## 6. 测试

- 清单校验：缺 `name` / 非法工具名 / `input_schema` 不合法 / `command` 不是列表 → 拒绝该插件；
- 清单 v2：`id`/`name` 同时出现且不一致 → 拒绝；版本不是 `X.Y.Z` → 拒绝；
  `config_fields` 非法（重名 / 类型不认识 / `select` 没 options / 默认值不在 options 里 /
  `max_length=0`）→ 拒绝；`ui.entry` 指向不存在的文件或 `..` → 拒绝；
  `kind=skill` 没有 `skills/` → 拒绝；`kind=hook` 没有 `entry` → 拒绝
  （`backend/tests/integrations/test_plugin_manifest_v2.py`）；
- 版本比较：`1.10.0` 新于 `1.9.0`（数值比较，不是字符串比较）；
- 发现：目录不存在返回空列表；坏插件被跳过且不影响好插件；
- 执行：正常返回；插件返回 `ok:false` → `tool_execution_failed`；插件超时 → `tool_timeout`；
  插件吐非 JSON → `tool_execution_failed`；
- 治理链：插件工具**默认被策略拒绝**（和内建工具一样）；
  参数不合 schema → 422；`requires_approval` → 挂起等待人工批准；
- 注册：`POST /tools/plugins/{name}/register` 在当前租户建出工具；
  重复注册 → 409；未注册时列表里 `installed=false`；`kind=skill` 注册 → 422；
- 越权：viewer 注册插件 → 403；跨租户看不到对方的注册；
- 渲染器：清单里写未知 `ui.renderer` → 插件仍可用，渲染器降级为默认；
- 市场：目录里放条目 → 能浏览、按关键词/分类过滤；租户管理员安装 → 403；
  平台超管安装 → 装上并能被插件目录发现；重复安装 → 409；卸载后目录消失；
  上传 zip → 进市场；zip-slip（`../../evil.txt`）→ 422 且目录外没有文件被写出来；
- 版本升级：市场版本更新后 `upgrade_available=true`；升级替换目录内容；
  同版本 409；降级默认 409、带 `allow_downgrade` 才换；未安装 404；非平台超管 403；
- 每 Agent 配置：默认值来自清单；未知字段 / 必填缺失 / 类型不符 → 422；
  删除后回到默认值；viewer 写配置 → 403；配置**确实**进了插件进程的信封
  （`backend/tests/integrations/test_plugin_config.py`）；
- 技能导入：导入后技能默认 `enabled=false`、来源是 `plugin:<name>`；
  同插件重复导入覆盖自己那份；撞上手工技能 → 409 且不覆盖
  （`backend/tests/integrations/test_plugin_skills_import.py`）；
- 插件前端资源：只出 `ui/` 子树、只出白名单类型、`..` 与符号链接越界 → 404，
  `ui.entry` 指到 `ui/` 之外 → 清单直接不合法
  （`backend/tests/integrations/test_plugin_ui.py`）；
- 前端加载器：渲染器按插件命名空间隔离、同一入口只取一次源码、
  没有 `setup` / `renderers` → 报错、组件抛错 → error boundary 退回 fallback
  （`frontend/src/features/chat/messages/pluginUi.test.ts`）；
- 钩子：清单事件校验、租户级启用、拒绝 / 改写参数 / 改写结果、
  崩溃与非法输出放行、未订阅事件不触发、viewer 不能启用
  （`backend/tests/integrations/test_plugin_hooks.py`）；
- 内置供给：至少 22 个条目、三种 kind 齐全、工具插件能真跑一次
  （`http_request` / `webhook_send` 用 `dry_run`，保持离线）、UI 入口是单文件 ESM、技能头能解析
  （`backend/tests/integrations/test_builtin_plugins.py`）。

## Octop `octop_ui` 兼容层

工具结果可以是 Octop 风格的 JSON 包络：

```json
{
  "octop_ui": {"renderer": "chart_card", "version": 1},
  "data": {"title": "收入"},
  "text": "..."
}
```

后端从 `octop_ui.renderer` 取渲染器名，随 `tool.result` 事件发给前端；工具定义里的
`config.renderer` 仍然优先。前端 `ToolResultView` 用同一个包络选插件渲染器，并把 `data`
解包后传给 `PluginRenderer`，与 Octop 上游语义一致；没有 `data` 时保留原始结果。
对象和 JSON 字符串两种形态都支持。实现见
`backend/app/services/tooling/core/gateway.py` 与
`frontend/src/features/chat/messages/toolRenderers.tsx`。

