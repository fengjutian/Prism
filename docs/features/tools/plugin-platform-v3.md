# Prism 插件平台设计（v3，Dify 蓝本）

<!-- acceptance: plugin-platform-v3-runtime status: in_progress -->
验收状态：**v3.x 待补：流式、模型调用钩子**（[验收证据](../../acceptance/evidence/plugin-platform-v3-runtime.md)）

> 状态：v3.0 已交付——清单与发现、SDK、长驻运行时、tool/hook/skill/同源 ESM app、
> 每包 venv 依赖安装、空闲回收、市场安装/上传/升级、插件管理列表与按组件注册、
> 租户级启用与既有治理链。
>
> 后续（v3.x，不在本次交付范围）：流式响应、模型调用钩子、`model`/`channel`/
> `datasource`/`trigger` 组件、`iframe` 应用、签名与依赖锁定。
>
> 蓝本：Dify Plugin（`manifest.yaml` + 多插件类型 + 插件守护进程 + 每插件独立虚拟环境 + Python SDK）。
>
> 吸收：Open WebUI（Filter 生命周期、Valves/UserValves、版本回滚）、Claude Code Plugins（一个插件包聚合多种扩展、marketplace）、Octop（插件前端应用与 `octop_ui`）、Grafana（签名与后端插件隔离）、MCP Apps（跨宿主 UI 互操作）、Home Assistant（manifest 与配置入口）、Backstage（权限与前端扩展）。

## 1. 为什么要有 v3

Prism 已经有 v2 插件协议，见 [plugin-protocol.md](plugin-protocol.md) 与 [plugin-hooks.md](plugin-hooks.md)。v2 解决的是「本地目录里放一个目录就有工具」，并且把安全边界做对了：安装只有平台超管能做，租户管理员只负责注册和启用，插件以独立子进程运行、拿不到主进程环境变量。

但它有四个结构性限制：

1. **一个插件目录只能贡献一种东西**：`kind` 只能是 `tool`、`skill` 或 `hook` 之一。一个面向某个系统的插件想同时带工具、技能、提示词和前端，只能拆成很多个目录，安装和版本管理都会碎片化。
2. **每次调用都新起一个进程**：拿不到长连接，也做不了流式输出和长驻状态；工具调用之外的扩展点（模型供应商、通道、数据源、触发器）根本没有承载位置。
3. **插件不能用第三方依赖**：为了保证宿主环境不被插件改动，v2 禁止 `env` 和依赖安装。这很安全，但也把「只有标准库能写插件」变成了事实上的限制，插件生态做不大。
4. **没有开发体验**：插件作者只面对一段 stdin/stdout JSON，没有 SDK、没有类型化的组件、没有本地调试与打包工具。

Dify 的插件体系刚好针对这四点：

- 插件包是一个 `.difypkg`，`manifest.yaml` 声明工具、模型、策略、端点、数据源、触发器等多种组件；
- 插件由 plugin daemon 管理，以 Python 进程运行，**每个插件一个虚拟环境、独立安装依赖**；
- 插件进程是**长驻**的，通过 stdin/stdout 管道收发 JSON，支持懒加载、流式响应和组件自动发现；
- 有 `dify_plugin` SDK 与 CLI，开发者面向基类写代码，不用自己拼协议。

v3 的方向就是：**在保留 v2 信任模型与治理链的前提下，把 Dify 的开发者模型搬进来**。不是照搬它的部署形态，也不是把插件塞回宿主进程。

## 2. 目标与非目标

### 2.1 目标

- **一个插件包、多种能力**：一个包可以同时贡献工具、钩子、技能、前端应用，以及后续的模型供应商、通道、数据源、触发器。
- **声明式清单 + Python SDK**：作者写 `manifest.yaml`、组件描述文件和 Python 类；宿主仍能校验清单、生成工具契约、做治理。
- **Dify 式运行时**：每个插件包一个长驻进程、一个独立虚拟环境；懒启动、超时、空闲回收、崩溃重启、流式响应、请求复用。
- **保持 v2 的治理链**：平台超管安装、租户管理员注册/启用、工具调用仍走 Schema → 策略 → 审计 → HITL；钩子仍默认不启用、失败放行。
- **平滑迁移**：现有 `plugin.json` 插件不用重写；v2 与 v3 共存，先引入新能力，再逐步迁移内置插件。

### 2.2 非目标（本版本明确不做）

- 不做独立的插件守护进程服务（Phase 1–3 由后端内嵌的 supervisor 管理子进程；需要水平扩展时再拆成独立进程，见第 15 节）。
- 不做插件代码的容器级沙箱。进程隔离和虚拟环境隔离能减少冲突，但插件仍以宿主用户身份运行，能读文件、能联网。需要更强隔离时仍走 `execution_type=executor` 或后续引入 WASM/容器。
- 不允许租户管理员安装、升级、卸载插件包。这会直接打开宿主代码执行的口子。
- 不在早期做插件签名和远程商店；先把包格式和运行时做稳，签名在 P4 接入。
- 不把插件进程和宿主进程的边界拆掉：**v3 仍然不 `import` 插件代码到主进程**。

## 3. 从其他框架吸收什么

| 来源 | 采用 | 不采用 / 推迟 |
| --- | --- | --- |
| Dify | 包格式、manifest、多类型组件、每插件 venv、长驻子进程、SDK、懒加载 | separate daemon 服务（先用内嵌 supervisor）；Dify 的具体字段名 |
| Open WebUI | `inlet`/`request`/`stream`/`outlet` 式钩子阶段；管理员/用户两级配置；Secret 字段加密；失败自动停用；版本兼容性校验 | 进程内运行；代码即插件的信任模型 |
| Claude Code Plugins | 一个包聚合多个扩展点；marketplace 的分发方式；受信任插件的 hooks 覆盖面 | 本地无租户的信任模型 |
| Octop | `apps` 独立页面、`iframe` 沙箱 + `postMessage` 桥上代理、`esm` 双模式、`octop_ui` 包络 | 全局启停、没有租户维度的权限模型 |
| Grafana | 插件签名与信任链（后续）；后端插件独立进程；版本兼容声明 | 把签名当成本期前置条件 |
| MCP Apps | 工具结果内 UI 的跨宿主约定（后续对齐） | 以 MCP 替代 Prism 自己的插件协议 |
| Home Assistant | manifest 声明依赖、配置入口、诊断与版本要求 | 集成直接跑在宿主进程 |
| Backstage | 前端插件的扩展点与权限框架 | npm 作为运行时包管理 |

## 4. 总体架构

```text
                        ┌──────────────────────────────┐
                        │        Prism 后端主进程        │
                        │                              │
   API ───────────────► │  PluginManager               │
                        │   ├─ 发现 / 校验 / 安装       │
                        │   ├─ 包与版本管理              │
                        │   ├─ 租户注册 / 市场           │
                        │   └─ 治理链适配 (Tool Registry)│
                        │                              │
                        │  PluginSupervisor            │
                        │   ├─ 进程表与生命周期          │
                        │   ├─ venv 与依赖安装           │
                        │   ├─ 请求多路复用 / 流式事件    │
                        │   └─ 超时 / 空闲 / 崩溃恢复     │
                        └──────────────┬───────────────┘
                                       │ stdin/stdout, JSON-RPC 行协议
                       ┌───────────────▼────────────────┐
                       │  Plugin Process（每包一个）       │
                       │  Prism Plugin SDK              │
                       │   ├─ Tool / Hook / Model / ... │
                       │   ├─ 组件发现与分发             │
                       │   └─ 宿主反向调用                │
                       └────────────────────────────────┘
```

职责边界：

- **PluginManager**：面向平台与租户的领域层。负责发现插件包、校验 manifest、安装/升级/卸载、市场浏览、租户注册、与工具表/钩子表/技能库对接。
- **PluginSupervisor**：运行时层。只认「包 id + 组件 id + 方法」，负责进程、venv、请求路由、超时与恢复。所有插件进程都由它管理。
- **插件进程**：由插件 SDK 驱动，不直接访问 Prism 数据库，不继承主进程环境变量。
- **插件包存储**：默认 `PLUGIN_DIR`（内置/已安装）与 `PLUGIN_MARKET_DIR`（市场条目）；v3 包在插件目录下增加自己的 `.venv/`（或由 `PLUGIN_VENV_DIR` 指定集中存放）。

## 5. 插件包与清单

### 5.1 包结构

```text
weather-suite/
├── manifest.yaml              # 必需，v3 清单
├── main.py                    # 必需，SDK 入口：from prism_plugin import Plugin
├── requirements.txt           # 可选，加载时安装到包自己的虚拟环境
├── icon.svg
├── tools/
│   ├── city_weather.yaml      # 组件描述
│   └── city_weather.py
├── hooks/
│   ├── guard.yaml
│   └── guard.py
├── skills/
│   └── weather-brief/
│       └── SKILL.md
└── ui/
    └── dist/
        └── index.js           # 可选，预构建前端，不执行 npm
```

打包产物叫 `.prismpkg`（zip，必须只有一个插件根，根上有 `manifest.yaml`）。zip 成员路径必须通过既有的安全相对路径校验：拒绝绝对路径、盘符、`..` 和符号链接。

### 5.2 manifest.yaml

```yaml
apiVersion: prism.plugin/v3
id: weather_suite
version: 1.2.0
name:
  zh: 天气套件
  en: Weather Suite
description: 城市天气查询、天气提示词和看板
author:
  name: Acme
  homepage: https://example.com
license: MIT
icon: icon.svg
tags: [weather, life]
group: lifestyle

runtime:
  language: python
  python: ">=3.12,<3.14"
  entrypoint: main
  timeout_seconds: 30
  idle_timeout_seconds: 300
  memory_mb: 256

requirements: requirements.txt

permissions:
  network: ["api.weather.example"]
  filesystem: []
  secrets: ["WEATHER_API_KEY"]

components:
  tools:
    - tools/city_weather.yaml
  hooks:
    - hooks/pii_redact.yaml
  skills: skills/
```

字段规则：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `apiVersion` | 是 | 必须是 `prism.plugin/v3`；没有它按 v2 处理 |
| `id` | 是 | 与 v2 同一套名字规则，且与目录名一致 |
| `version` | 是 | `X.Y.Z`，数值比较，不允许回退式字符串比较 |
| `name` | 否 | 字符串或 `{locale: string}`，用于界面展示 |
| `description` | 否 | ≤ 2000 字 |
| `runtime` | 是 | `language` 只支持 `python`；`entrypoint` 是模块名（默认 `main`） |
| `runtime.python` | 否 | 声明解释器版本范围，宿主选择兼容解释器时校验 |
| `runtime.timeout_seconds` | 否 | 单次调用的默认超时，上限 60 |
| `runtime.idle_timeout_seconds` | 否 | 长驻进程的空闲回收时间，0 表示不回收 |
| `runtime.memory_mb` | 否 | 期望资源上限；Phase 1 仅记录，后续由 supervisor 执行 |
| `requirements` | 否 | 相对路径，默认 `requirements.txt`；存在则在安装时装入该包虚拟环境 |
| `permissions` | 否 | 声明式权限，见第 9 节；当前用于展示与审计，不构成 OS 级沙箱 |
| `components` | 是 | 至少有一种组件 |

### 5.3 组件描述文件

工具描述 `tools/city_weather.yaml`：

```yaml
id: city_weather
name:
  zh: 城市天气
  en: City Weather
description: 查询城市当前天气
entry: tools/city_weather.py
class: CityWeatherTool
input_schema: ./city_weather.schema.json   # 或内联 JSON Schema
read_only: true
requires_approval: false
ui:
  renderer: weather_card
config_fields:
  - {name: units, type: select, options: [metric, imperial], default: metric}
```

钩子描述 `hooks/pii_redact.yaml`：

```yaml
id: pii_redact
events: [before_tool, after_tool]
entry: hooks/pii_redact.py
class: PiiRedactHook
timeout_seconds: 3
```

约定：

- 组件 `id` 在同一插件内按类型唯一；工具在租户工具表里的完整名字是 `<插件 id>.<组件 id>`（如 `weather_suite.city_weather`），避免多个插件同名。v2 插件仍用裸插件名，保证已有工具定义不变。
- `entry` 必须是包内相对路径；`class` 是入口模块里的类名。SDK 负责 import 并实例化。
- 每个组件描述里允许声明自己的 `timeout_seconds` 和 `config_fields`；顶层 `runtime` 提供默认值。
- 旧插件没有 `apiVersion` 时继续走 v2 适配器：一个 `plugin.json` 映射成只有一个组件的 v3 视图，执行仍走 v2 的每次调用子进程路径（见第 13 节）。

## 6. 组件类型与扩展点

| 类型 | 谁调用 | 组件提供什么 | 计划阶段 |
| --- | --- | --- | --- |
| `tool` | Agent / 工作流 | 一个可调用动作（参数 Schema、结果） | P1 |
| `hook` | 宿主事件循环 | 在事件点检查、拒绝、改写 | P1（工具事件）/ P2（模型事件） |
| `skill` | Agent 启动/技能库 | `skills/<name>/SKILL.md` | P1 |
| `app` | Dashboard 侧边栏/独立路由 | 一个同源 ESM 前端页面（当前与 v2 共用模型） | P3（ESM 已接入；iframe 后续） |
| `model` | 模型网关 | LLM/Embedding/Rerank/TTS 等供应商适配 | P2 |
| `channel` | 消息网关 | 新 IM 通道实现 | P3 |
| `datasource` | 知识库 | 外部文档导入 | P3 |
| `trigger` | 调度/事件总线 | webhook、定时、上游事件 | P3 |

钩子事件先定义工具事件与模型事件两条主线，借鉴 Open WebUI 的 Filter 阶段：

- `before_tool` / `after_tool`：保持 v2 语义；
- `before_model` / `after_model`：模型调用前改写消息/工具定义（需要在协议里明确允许的字段），调用后拿响应；
- 更细的 `request` / `stream` / `outlet` 阶段作为后续扩展，不一次性都开放。

钩子的三条既有原则不变：默认不启用、失败放行、`before_tool` 看不到 secret 明文；改写参数后重新过 Schema。

## 7. 运行时与调用协议

### 7.1 进程模型

- 每个**已安装插件包**懒启动一个长驻子进程；首次调用或首次订阅事件时启动。
- 声明了 `requirements.txt` 的包会有独立虚拟环境（`plugins/<id>/.venv`），首次启动前安装依赖，
  并用 requirements 内容的哈希标记避免重复安装；没有 requirements 的包直接复用宿主解释器。
  `PLUGIN_INSTALL_DEPENDENCIES=false` 时不会联网安装，只复用已有环境。
- 进程以插件目录为 cwd，环境变量使用宿主白名单（沿用 v2 的 `_plugin_env`），不传 `os.environ`。
- 一个 supervisor 实例管理所有插件进程；支持空闲回收、最大并发、超时、崩溃重启（带退避）。
- 插件进程 stdout 只用于协议消息；日志写 stderr；宿主对协议行大小设上限。

### 7.2 协议

v3 使用按行分隔的 JSON-RPC 2.0 风格消息，兼容未来拆分独立 daemon：

```json
// 宿主 → 插件（初始化）
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocol":"prism.plugin/3","plugin":"weather_suite","version":"1.2.0"}}

// 宿主 → 插件（工具调用）
{"jsonrpc":"2.0","id":2,"method":"invoke","params":{"component":"tool","id":"city_weather","arguments":{"city":"上海"},"config":{"units":"metric"},"context":{"agent_id":"agt_...","tenant_id":"..."}}}

// 插件 → 宿主（成功）
{"jsonrpc":"2.0","id":2,"result":{"ok":true,"result":{...}}}

// 插件 → 宿主（流式）
{"jsonrpc":"2.0","method":"stream","params":{"request_id":2,"chunk":{...}}}
```

- `initialize` 返回插件声明的组件列表与协议版本；版本不匹配时拒绝启动。
- 请求带 `id`，支持并发请求；`cancel` 用于取消长任务。
- 工具结果保留 `ok/result/error` 语义，便于复用现有 `parse_plugin_result` 与错误映射。
- **反向调用**（插件 → 宿主）使用 `host.*` 方法，例如 `host.log`、`host.progress`、`host.secret`（仅 Phase 2 按需开放）。反向调用必须经过同样的权限检查，且不能在插件进程里直接读数据库。
- 流式输出只影响体验：**最终结果仍要落一份完整结果参与治理链**（审计、截断、旁路存放），不能因为流式而绕过策略或审计。

### 7.3 与 v2 的关系

v2 的 `run_plugin`（每次调用起进程）保留，作为兼容路径；v3 的 `PluginSupervisor` 是新增路径。`execution_type=plugin` 的工具在调用时按插件包的 `apiVersion` 分派到两条路径。内置供给和已有市场插件不需要立即改写成 v3。

## 8. 配置与凭据

v2 的 `config_fields` 是「每 Agent 配置」，模型看不到也改不了；v3 在此基础上分两层（借鉴 Open WebUI 的 Valves / UserValves）：

| 范围 | 谁配置 | 例子 | 存储 |
| --- | --- | --- | --- |
| 平台/租户级 | 平台超管/租户管理员 | 模型供应商 API Key、通道凭据 | 租户或全局配置表，Secret 字段加密 |
| Agent 级 | 租户成员（有 `write:tools`） | 工具的偏好、阈值 | 现有 `AgentToolConfig` |
| 用户级（后续） | 每个用户 | 个人 API Key、输出格式 | 后续新增表，不进模型上下文 |

字段类型在 `text/number/boolean/select` 基础上增加 `secret`（或 `type: text` + `secret: true`）。Secret 字段：

- 入库前用现有密钥体系加密，读取接口永远返回遮蔽值；
- 只在调用时解密注入，且不进入模型可见的 `arguments`；
- 钩子的 `before_tool` 仍先看到 `${secret:NAME}` 占位符，而不是明文。

配置解析优先级：Agent 级 > 租户/平台级 > 组件默认值；新增字段带默认值时，旧配置不会因此拿到 `undefined`。

## 9. 安全与治理

### 9.1 信任边界

沿用 v2 的拆分，并在 v3 里保持：

| 动作 | 谁能做 | 说明 |
| --- | --- | --- |
| 浏览市场 | `read:tools` | 只看，不执行 |
| 注册组件到租户工具表 | `write:tools` | 只让组件出现，仍要 allow 规则 |
| 启用钩子/应用 | `write:tools` | 租户自己的决定 |
| 安装/升级/卸载/上传插件包 | 平台超管 | 装一个包就是一次任意代码执行 |

v3 不改变这一点。插件包的 `requirements.txt` 也由平台超管在安装时触发安装，属于宿主动作；租户管理员不能新增依赖。

### 9.2 威胁与对策

- **任意代码执行**：安装即执行。只有平台超管可安装；安装、升级、启用都写审计。
- **依赖供应链**：Phase 1 先记录 `requirements.txt` 与安装日志；P4 引入锁定/哈希、签名包和可选离线安装。
- **插件读宿主文件/联网**：进程隔离不是文件系统隔离。manifest 的 `permissions` 是声明，不是强制；文档必须如实说明。需要更强隔离时用 `executor` 容器或后续 WASM。
- **密钥泄露**：插件拿不到主进程环境变量；Secret 只在调用时按需注入；钩子先于 Secret 解析。
- **前端应用**：当前复用 v2 的同源 `esm` 模型（入口限定 `ui/` 子树、文件大小上限、按权限过滤）；`iframe` 沙箱与 `postMessage` 桥接作为后续能力，不在本期开放。
- **钩子绕过**：默认不启用；改写参数重新过 Schema；失败放行只适用于附加检查，强约束用 `PolicyEngine`。
- **资源耗尽**：单次超时、输出上限、最大并发、内存声明；后续由 supervisor 执行内存上限。

### 9.3 与多租户

- 插件包是全局的，租户只拥有「注册、配置、启用」记录；跨租户看不到彼此的注册和配置。
- 插件组件的工具名全局唯一（`plugin_id.component_id`），避免租户间同名冲突。
- 未来独立的插件守护进程若需要按租户路由，必须把 `tenant_id` 放进请求上下文，而不是让插件自行推断。

## 10. 市场与分发

- 本地市场目录继续作为真相来源：`backend/market/plugins` 或 `PLUGIN_MARKET_DIR`。
- 市场同时识别 v2 `plugin.json` 与 v3 `manifest.yaml`；安装是复制包并准备虚拟环境；
  升级先解压到临时目录校验，再整体替换，失败保留旧版本。
- 版本比较继续用数值三元组；插件清单可声明 `prism` 兼容范围（后续字段），不兼容时拒绝安装并给出明确原因。
- P4 对齐 Dify/Octop 的远程目录模式：只允许同源的下载地址，目录有大小和超时限制；签名作为可选的信任链。
- 包上传继续逐个成员校验路径，拒绝符号链接与路径逃逸。

## 11. 数据模型与接口

### 11.1 数据模型（建议）

- 复用：`ToolDefinition`（工具注册）、`AgentToolConfig`（每 Agent 配置）、`PluginHookBinding`（钩子启用）。
- 新增（Phase 2 起）：
  - `PluginPackage`：包 id、版本、manifest 摘要、安装时间、安装者、来源（内置/市场/上传），全局表。
  - `PluginComponent`：可选；若 manifest 已落文件系统，可先不建表，扫描即可。
  - `PluginConfig`：租户/平台级配置与 Secret 引用；Secret 密文按现有加密方案存储。
  - `PluginApp`：若 apps 元数据需要查询与权限分配，再单独建表。
- 暂不新增表时，包信息可从插件目录 + manifest 重建；先把写入路径（安装/升级）和查询路径做稳。

### 11.2 接口（建议）

- 现有 `/api/v1/tools/plugins/*` 保留，继续服务 v2 与工具注册。
- 新增顶层 `/api/v1/plugins/*` 作为 v3 门面（Phase 2 起逐步接入）：
  - `GET /api/v1/plugins`：已安装包与组件摘要；
  - `POST /api/v1/plugins/install` / `DELETE /api/v1/plugins/{id}`：平台超管；
  - `GET /api/v1/plugins/market`：市场；
  - `GET/PUT /api/v1/plugins/{id}/config`：租户/Agent 配置；
  - `PUT /api/v1/plugins/{id}/components/{component}/enable`：租户注册/启用；
  - `GET /api/v1/plugins/apps`：当前用户可见的应用。
- 迁移期新旧接口可并行，但写路径只保留一套实现（领域层复用）。

## 12. 前端扩展

- 包管理页：按插件展示组件、版本、权限、安装状态、升级/回滚入口；v3 包在列表中
  展开成工具/钩子/技能条目，工具条目通过 `package` + `component` 注册。
- 工具渲染：继续支持内置渲染器与包内 ESM 渲染器；`octop_ui` 兼容保留。
- 独立应用：当前为同源 `esm`（受信任插件、入口限定 `ui/` 子树、按权限过滤）；`iframe` 沙箱与 postMessage 桥接留到后续。
- 配置界面由组件描述文件的 `config_fields` 驱动，Secret 字段用专用输入控件，读取只返回掩码。

## 13. 兼容与迁移

1. v2 的 `plugin.json` 继续被识别，映射为单组件 v3 视图；执行仍走 v2 路径。
2. 工具名：v2 保持裸插件名；v3 用 `<plugin>.<component>`。注册时写入 `ToolDefinition.config` 的仍是插件/组件标识，不存命令与路径。
3. 市场条目：v2 与 v3 混合存在；v3 条目必须带 `apiVersion`，市场详情展示组件类型。
4. 内置供给：先不动，P1 加 v3 加载器与测试后，再把内置插件逐个迁移；迁移前不删 v2 文档与路径。
5. 文档：新功能以 v3 文档为准，v2 文档保留为「旧协议/兼容路径」。

## 14. 实施计划

| 阶段 | 内容 | 验收 |
| --- | --- | --- |
| **P0 文档** | 本文档；确认 manifest 字段与信任边界 | 评审通过，字段表无歧义 |
| **P1 清单与包** | ✅ v3 manifest 解析与校验；组件描述文件解析；v2 兼容适配；包结构校验；测试 | `pytest` 覆盖合法/非法清单、多组件、v2 映射、路径校验 |
| **P2 运行时** | 🚧 `prism_plugin` SDK；`PluginSupervisor` 长驻进程、JSON-RPC、超时/崩溃、空闲回收；tool 与 hook 调用及宿主事件接入；v3 组件注册与 executor 分派；requirements 安装到每包 `.venv`。待补：流式、模型调用钩子 | 一个 v3 示例插件可注册、调用、超时；v3 钩子可按租户启用并拒绝/改写；旧 v2 插件回归通过；流式待补 |
| **P3 类型扩展** | 🚧 `app`（同源 ESM）已接入；待补：`model`、`iframe` 应用、`channel`、`datasource`、`trigger`；模型调用钩子 | 每类至少一个示例插件与集成测试 |
| **P4 分发与信任** | 远程目录、签名/哈希、版本兼容声明、锁定依赖；包管理 UI | 安装/升级/回滚/签名校验测试；文档更新 |

P1 的实现位置：

- `backend/app/services/plugins/`（新领域包）：`models.py`、`manifest.py`、`legacy.py`、`discovery.py`；
- 与现有 `backend/app/services/integrations/plugins.py` 共用名字规则与 schema 校验；
- 测试：`backend/tests/integrations/test_plugin_v3_manifest.py`。

P2 的实现位置：

- SDK：`packages/prism-plugin-sdk/`（`prism_plugin.plugin`；工具/钩子基类与 JSON-RPC 进程循环）；
- 运行时：`backend/app/services/plugins/runtime.py`（`PluginSupervisor` / `PluginProcess`）；
- 注册：`POST /api/v1/tools/plugins/{name}/components/{component}/register`
  （`backend/app/api/v1/tools/plugins.py`）；`GET /api/v1/tools/plugins`
  会把 v3 工具/钩子/技能展开成管理界面条目，前端按 `package` + `component` 注册；
- 执行分派：`backend/app/services/tooling/core/executor.py` 的 `_execute_plugin`，
  按 `config.component` 走 v3，v2 保持原路径；
- 市场：`backend/app/services/integrations/plugin_market.py` 统一用 v3 发现层读取
  v2/v3 包；v3 包可走现有安装、上传、升级与卸载接口；
- 测试：`backend/tests/integrations/test_plugin_v3_runtime.py`、
  `test_plugin_v3_api.py`，以及 `packages/prism-plugin-sdk/tests/`。

v3 Apps 采用与 v2 相同的同源 ESM 模型：

- 清单 `components.apps` 指向应用描述文件；解析后复用 `PluginApp`（入口限定 `ui/`，
  只允许 `esm`，按 `permission` 过滤）；
- 列表接口 `GET /api/v1/tools/plugins/apps` 统一遍历 v2/v3 包；
- 静态资源 `GET /api/v1/tools/plugins/{id}/ui/{path}` 通过统一发现查找插件目录。

v3 钩子接入现有租户级启用接口：

- `PUT/DELETE /api/v1/tools/plugins/{package}/hook` 以包 id 启用；启用后按组件
  `events` 逐条路由，`before_tool` / `after_tool` 与 v2 钩子共用同一事件循环；
- 失败放行、超时、默认不启用与能力边界保持一致；
- 一个包有多个钩子组件时，启用记录作用在包上，各组件按自己声明的事件触发。

v3 技能复用现有导入接口：

- `POST /api/v1/tools/plugins/{id}/skills/import` 对 v2 `kind=skill` 与 v3
  `components.skills` 都生效；v3 技能默认停用，来源仍标记为 `plugin:<id>`；
- 同名技能来自其他来源时仍返回 409，不覆盖别人的内容。

## 15. 风险与待确认

1. **是否把 plugin daemon 拆成独立服务**：Phase 1–3 先用后端内嵌 supervisor；多实例部署或插件隔离需求明确后再拆。拆分会带来协议、鉴权、重启与多租户上下文传递问题，不提前做。
2. **依赖安装策略**：当前默认允许（`PLUGIN_INSTALL_DEPENDENCIES=true`），requirements 内容变化会重装；
   锁定哈希、离线包与失败的依赖回滚仍需后续确认。
3. **模型供应商插件的边界**：模型插件要自己调用模型，还是通过宿主网关调用？前者灵活但密钥需注入插件；后者可控但限制供应商实现。P3 前必须定。
4. **v2 工具名与 v3 组件名的兼容**：是否允许一个 v2 插件升级为 v3 后保留裸工具名；建议保留重定向，避免已注册工具失效。
5. **签名与第三方来源**：Prism 当前市场是运维投放的目录，没有第三方供应链；签名应在引入远程目录时同步做，而不是后补。
6. **资源限制**：`memory_mb`、并发、文件系统/网络权限在 Linux 上可用 cgroup/seccomp 实现，Windows 上需要不同方案；Phase 1 先声明与记录，不假装已强制。
