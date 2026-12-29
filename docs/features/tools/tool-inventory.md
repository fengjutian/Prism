# 工具清单（Tool Inventory）

> 状态：**随代码维护**。新增、下线、改默认值都要同步本表。
> 最后核对：`backend/app` 的 `ensure_*_tools()` 与 `tool_executor` 内建映射（2026-12）。
> 相关文档：[tool-catalog.md](tool-catalog.md)（工具目录）、
> [tool-result-offload.md](tool-result-offload.md)（大结果旁路）、
> [web-search.md](web-search.md)、[browser-automation.md](browser-automation.md)

## 0. 怎么读这张表

**执行方式**（`ToolDefinition.execution_type`）：

| 值 | 含义 |
|---|---|
| `builtin` | 后端进程内的实现（本表绝大部分） |
| `plugin` | 插件目录里的 Python 入口 |
| `mcp` | 运维在 `MCP_SERVERS` 里声明的 MCP 服务器 |
| `executor` | Docker 执行器里的脚本 |

**「模型能不能用」要同时过四道闸**：

1. **注册表**：工具存在且 `enabled=true`；
2. **策略**：`PolicyEngine` 放行（deny-by-default，命中 allow 规则或属于 `DEFAULT_ALLOWED_TOOLS`）；
3. **绑定**：`tool_scope` 为 `all_allowed` 时不额外限制，`allowlist` 时仅允许列表中的工具，`none` 时禁用工具；
4. **会话模式**：Ask / Plan 模式只保留 `read_only=true` 的工具。

所以「自动注册」只解决第 1 道闸，**不等于模型看得见**。

**「默认放行」**：没有任何策略规则命中时也放行（`DEFAULT_ALLOWED_TOOLS`）。
目前只有 15 个：`artifact.read`、`artifact.list`、`artifact.files`、`memory_search`、
`memory_get`、`memory_save`、`knowledge_search`、`write_todos`、`send_file_to_user`、
`agent_list`、`cronjob.list`、`ask_user_question`、`web_search`、`web_fetch`、`current_time`。

## 1. 全量清单（按分组；具体名字以本表为准）

### 1.1 基础

| 工具 | 作用 | 执行 | 只读 | 默认放行 | 注册方式 | 实现 |
|---|---|---|---|---|---|---|
| `artifact.read` | 读取被旁路的工具结果切片 | builtin | ✅ | ✅ | 自动（启动 / 首次调用） | `services/tooling/core/offload.py` |
| `artifact.list` | 列出本会话被旁路的结果（找回 `invocation_id`） | builtin | ✅ | ✅ | 自动（启动 / 首次调用） | 同上 |
| `current_time` | 当前时间 + 时区 + 中英文星期（移植自 octop-harness） | builtin | ✅ | ✅ | 自动（启动 / 首次调用） | `services/tooling/builtin/current_time.py` |
| `desktop.installed_software` | 列运行 Agent Core 的机器上已安装的软件（Windows 注册表 / macOS 应用包 / Linux dpkg・rpm・pacman・flatpak・snap），按名称排序、支持过滤与分页 | builtin | ✅ | ❌ | 自动（启动 / 首次调用） | `services/tooling/builtin/installed_software.py` |
| `echo` | 回显文本，调试用 | builtin | ❌ | ❌ | **手工注册** | `services/tooling/core/executor.py` |

> `desktop.installed_software` 只注册、不默认放行（软件清单属于用户数据），需要管理员写
> allow 策略或由 Agent 所有者授权；它枚举的是**运行 Agent Core 的机器**，服务端部署时
> 不是调用者自己的电脑。

### 1.2 记忆

| 工具 | 作用 | 执行 | 只读 | 默认放行 | 注册方式 | 实现 |
|---|---|---|---|---|---|---|
| `memory_search` | 在长期记忆里检索事实 | builtin | ✅ | ✅ | 自动（按租户播种） | `services/memory_store/tools.py` |
| `memory_get` | 按 id 读一条记忆的原文与来源证据 | builtin | ✅ | ✅ | 自动 | 同上 |
| `memory_save` | 写入一条跨会话事实 | builtin | ❌ | ✅ | 自动 | 同上 |

### 1.3 知识库

| 工具 | 作用 | 执行 | 只读 | 默认放行 | 注册方式 | 实现 |
|---|---|---|---|---|---|---|
| `knowledge_search` | 检索知识库分块，返回带 `citation` 的命中 | builtin | ✅ | ✅ | 自动（租户有知识库时） | 网关分支 `services/tooling/core/gateway.py` |

> 会话级知识注入不依赖这个工具（见 `services/conversations/conversation_knowledge.py`）；
> 工具只在模型想主动多查一轮时用。没有库的租户不注册它——注册了也只会白调一轮。
> 默认放行只免掉「先写 allow 规则」这一步，**per-KB 的 Agent 白名单与 ABAC 仍然逐次生效**。

### 1.4 联网

| 工具 | 作用 | 执行 | 只读 | 默认放行 | 注册条件 | 实现 |
|---|---|---|---|---|---|---|
| `web_fetch` | 抓公网 URL，抽正文纯文本（拒私网、不跟 302） | builtin | ✅ | ✅ | `WEB_FETCH_ENABLED=true`（默认） | `services/tooling/builtin/web.py` |
| `web_search` | 检索词 → 标题 / 链接 / 摘要 | builtin | ✅ | ✅ | 需 `WEB_SEARCH_PROVIDER` + `WEB_SEARCH_API_KEY` | 同上 |

### 1.5 本地文件（桌面授权目录）

| 工具 | 作用 | 执行 | 只读 | 默认放行 | 注册条件 | 实现 |
|---|---|---|---|---|---|---|
| `local_directory.list` | 列目录（相对路径、最多 4 层） | builtin | ✅ | ❌ | `LOCAL_DIRECTORY_CONFIG_FILE` 已配置 | `services/tooling/workspace/directory_tree.py` |
| `local_directory.glob` | 按通配模式找文件（`**/*.tsx`） | builtin | ✅ | ❌ | 同上 | 同上 |
| `local_directory.grep` | 按正则搜文件内容，返回路径/行号/该行 | builtin | ✅ | ❌ | 同上 | 同上 |
| `local_directory.read` | 读授权目录里的 UTF-8 文本 | builtin | ✅ | ❌ | 同上 | `services/tooling/workspace/local_directory.py` |
| `local_directory.read_document` | 把一个文件读进对话：PDF / docx / xlsx / HTML 抽文本（分页，单次 ≤ 12000 字符）；**图片登记成产物进视觉通道，并用 OCR 兜底** | builtin | ✅ | ❌ | 同上 | 同上（复用 `knowledge_base/parsing.py` 与 `knowledge_base/ocr.py`） |
| `local_directory.edit` | 按片段替换（要求唯一命中，或 `all=true`） | builtin | ❌ | ❌ | 同上 + Agent 有写授权 | 同上 |
| `local_directory.modify` | 覆盖已有文件 | builtin | ❌ | ❌ | 同上 + Agent 有写授权 | 同上 |
| `local_directory.create` | 新建文件 | builtin | ❌ | ❌ | 同上 | 同上 |

> 写操作额外要求 `Agent.local_directory_grant_key`，并落 `file_checkpoint` 供回滚。
> **注意**：它只覆盖「用户授权的那一个目录」，不是通用工作区读写。

### 1.6 代码仓库

| 工具 | 作用 | 只读 | 注册条件 |
|---|---|---|---|
| `git.status` | 工作区状态 | ✅ | `GIT_REPOSITORY_ROOTS` 等仓库根非空 |
| `git.diff` | 差异 | ✅ | 同上 |
| `git.log` | 提交历史 | ✅ | 同上 |
| `git.stage` | 暂存 | ❌ | 同上 |
| `git.unstage` | 取消暂存 | ❌ | 同上 |
| `git.commit` | 提交 | ❌ | 同上 |

实现：`services/tooling/builtin/git.py`（子进程 + 仓库根白名单）。

### 1.7 浏览器

| 分组 | 工具 | 说明 |
|---|---|---|
| 观察（只读） | `browser.navigate` `browser.dom_tree` `browser.screenshot` `browser.scroll` `browser.hover` `browser.wait` `browser.go_back` `browser.go_forward` `browser.reload` | 打开页面、拿带 ref 的 DOM、截图（落产物） |
| 操作（写） | `browser.click` `browser.fill` `browser.type` `browser.press` `browser.select` | Ask / Plan 模式下自动不可见 |
| 条件开放 | `browser.eval_js` | 双开关（`BROWSER_ENABLED` + `BROWSER_EVAL_JS_ENABLED`）+ 每次审批 |

共 15 个。注册条件：`BROWSER_ENABLED=true` 且装了 `octop-browser`；主机可再受
`BROWSER_ALLOWED_HOSTS` 限制。实现：`services/browser/tools.py`。

> `BROWSER_ENABLED` 也是租户级运行时设置键：在「设置 → 运行时设置」里打开即可，
> 保存后当场注册 14 个工具（`browser.eval_js` 另有独立开关 + 逐次审批，不跟它一起开）。

### 1.8 技能管理

| 工具 | 作用 | 只读 |
|---|---|---|
| `skill.list` | 列技能 | ✅ |
| `skill.search` | 搜技能市场 | ✅ |
| `skill.inspect` | 看技能详情 | ✅ |
| `skill.install` | 安装 | ❌ |
| `skill.remove` | 卸载 | ❌ |

注册条件：`SKILL_MANAGER_TOOLS_ENABLED=true`（默认关；同样是租户级运行时设置键，
界面上打开即注册）。实现：`services/tooling/builtin/skills.py`。

### 1.9 办公

| 工具 | 作用 | 只读 | 注册条件 |
|---|---|---|---|
| `office.exec` | 在 Office 镜像里执行命令，生成 / 修改 / 校验 docx、xlsx、pptx；成品写进 `/workspace/output/` 自动收集为产物 | ❌ | `EXECUTOR_OFFICE_IMAGE` 已配置 |

实现：`services/tooling/office/shared/execution.py`（Docker 执行器 + 输入产物只读挂载）。

### 1.10 协作

| 工具 | 作用 | 只读 | 注册方式 | 实现 |
|---|---|---|---|---|
| `agent_list` | 列出当前租户里的 Agent（id / 名字 / 描述 / 模型），派活前先看清楚 | ✅ | 自动 | `services/tooling/builtin/agents.py` |
| `spawn_subagent` | 派一个子运行给指定 Agent（团队会话里只允许派给成员） | ❌ | 自动（注册）/ 需人工授权 | 网关分支 + `services/agents/collaboration/subagents.py` |

> `spawn_subagent` 会被自动注册，但**策略仍是 deny-by-default**：派活等于以另一个
> Agent 的身份花模型额度，必须由人写一条 allow 规则。注册只解决「工具页上看不见、
> 管理员连 schema 都没得填」的问题。

### 1.11 计划与交付

| 工具 | 作用 | 只读 | 默认放行 | 注册方式 | 实现 |
|---|---|---|---|---|---|
| `write_todos` | 维护任务待办清单（完整清单 → 计数与下一步提示；落 `conversations.todos`，每轮注入） | ❌ | ✅ | 自动 | `services/tooling/builtin/todos.py` |
| `send_file_to_user` | 把一份产物交付给用户，返回可下载链接 | ❌ | ✅ | 自动 | `services/tooling/builtin/delivery.py` |
| `artifact.files` | 列出本会话生成过的产物（artifact_id / 文件名 / 大小 / 下载地址） | ✅ | ✅ | 自动 | 同上 |

> `artifact.files` 是交付的**反向查找**：上下文裁掉之后，模型仍能把
> 「上一轮生成的那个 docx」找回来交给 `send_file_to_user`。与
> `artifact.list`（列被旁路的**工具结果**）是两回事，别混。

> 两者都移植自 octop-harness。`write_todos` 已落会话级存储并每轮注入
> （`services/conversations/todos.py`）；`send_file_to_user` 目前是「链接交付」。
> 聊天里都已有专用视图（清单勾选 / 下载卡片），见
> `frontend/src/features/chat/messages/toolRenderers.tsx`。

### 1.12 定时任务

| 工具 | 作用 | 只读 | 默认放行 | 实现 |
|---|---|---|---|---|
| `cronjob.list` | 列这个 Agent 的定时任务 | ✅ | ✅ | `services/tooling/builtin/cron.py` |
| `cronjob.create` | 建任务：按 cron 周期性跑一段提示词 | ❌ | ❌ | 同上 |
| `cronjob.update` | 改名称 / 提示词 / cron / 启用状态 | ❌ | ❌ | 同上 |
| `cronjob.delete` | 删除任务 | ❌ | ❌ | 同上 |

> 作用域硬编码为「当前 Agent 自己的任务」，模型没有 `agent_id` 参数；
> 别人的任务按「不存在」处理。**不做 `run_now`**：它会在一次工具调用里派生
> 一整次运行（递归、计费、审批），该由人点。
> 领域逻辑与 REST 路由共用 `services/scheduling/jobs.py`。

### 1.13 人工提问

| 工具 | 作用 | 只读 | 默认放行 | 注册方式 | 实现 |
|---|---|---|---|---|---|
| `ask_user_question` | 在决策岔路口问用户，运行暂停到用户回答后按答案续跑 | ❌ | ✅ | 自动（`requires_approval=true`） | `services/tooling/builtin/ask_user.py` |

> 每次调用都会落一条 `ToolApproval` 并让运行进入 `waiting_approval`；
> 回答走 `POST /api/v1/approvals/{id}/answer`，**不执行工具本体**，
> 答案作为那次调用的结果回灌。没有交互通道时返回「自行选默认值并说明假设」。

### 1.14 电脑操作（授权桌面）

| 工具 | 作用 | 只读 | 默认放行 | 注册方式 | 实现 |
|---|---|---|---|---|---|
| `computer.list_windows` | 列出本机顶层窗口（标题 / 类名 / 进程号 / 位置 / 前台标记） | ✅ | ❌ | `COMPUTER_ENABLED=true` | `services/tooling/builtin/computer.py` |
| `computer.screenshot` | 截整屏或指定窗口当前显示的内容 | ✅ | ❌ | 同上 | 同上 |
| `computer.analyze` | 对截图做视觉理解（文字 / 控件 / 表格 / 异常 / 不确定区域） | ✅ | ❌ | 同上 | 同上 |
| `computer.authorize` | 申请一条有界授权（作用域 / 窗口 / TTL） | ✅ | ❌ | 同上 | 同上 |
| `computer.revoke` | 撤销一条授权 | ✅ | ❌ | 同上 | 同上 |
| `computer.click` | 鼠标点击 | ❌ | ❌ | 同上（恒 `requires_approval=true`） | 同上 |
| `computer.type` | 输入文本 | ❌ | ❌ | 同上（恒 `requires_approval=true`） | 同上 |
| `computer.key` | 按键 / 组合键 | ❌ | ❌ | 同上（恒 `requires_approval=true`） | 同上 |

> 默认关闭（`COMPUTER_ENABLED=false`）时**一个都不注册**。截屏与键鼠分开授权，
> 键鼠三类恒需人工审批。详见 [computer-control.md](computer-control.md)。

## 2. 需要手工注册的内置实现

只剩一个名字**执行器认识**，但不会自动播种，必须管理员在「工具」页注册
（`POST /api/v1/tools`，带 `input_schema`）：

- `echo` —— 调试用的回显。

`knowledge_search` 与 `spawn_subagent` 已改为**按租户自动注册**
（有知识库才注册前者），但前者进了 `DEFAULT_ALLOWED_TOOLS`、后者仍然
deny-by-default——注册与授权是两件事。

**注册 ≠ 有执行能力**：`execution_type=builtin` 只认内置实现白名单里的名字，
自造一个名字注册上去，模型能看见、能调用，但执行时会失败。

## 3. 动态工具源（不在这张表里）

| 来源 | 说明 |
|---|---|
| 插件 | `backend/market/plugins/*` 或用户安装的插件包；`execution_type=plugin` |
| MCP | `MCP_SERVERS` 声明的服务器，工具名由服务器决定（`mcp`） |
| 执行器 | `execution_type=executor`，脚本在 Docker 里跑 |
| 自定义 | 管理员注册的任意工具定义（无内置实现则只有 schema） |

动态工具同样要过策略与绑定两道闸，且插件可用 `before_tool` / `after_tool` 钩子改写参数与结果。

## 4. 开关与环境变量速查

| 变量 | 默认 | 影响的工具 |
|---|---|---|
| `MAX_TOOL_ITERATIONS` | `24` | 不是工具，但决定一次运行能调几轮 |
| `WEB_FETCH_ENABLED` / `WEB_FETCH_MAX_BYTES` / `WEB_FETCH_MAX_CHARS` | `true` / `512KB` / `20000` | `web_fetch` |
| `WEB_SEARCH_PROVIDER` / `_ENDPOINT` / `_API_KEY` | 空 | `web_search`（空 = 不注册） |
| `WEB_ALLOWED_HOSTS` | 空 | `web_fetch` 主机白名单（空 = 只拦私网） |
| `LOCAL_DIRECTORY_CONFIG_FILE` | 空 | `local_directory.*` |
| `GIT_REPOSITORY_ROOTS` | 空 | `git.*` |
| `BROWSER_ENABLED` / `BROWSER_EVAL_JS_ENABLED` | `false` / `false` | `browser.*` / `browser.eval_js` |
| `BROWSER_ALLOWED_HOSTS` / `BROWSER_MAX_SESSIONS` | 空 / `4` | `browser.*` |
| `SKILL_MANAGER_TOOLS_ENABLED` | `false` | `skill.*` |
| `EXECUTOR_OFFICE_IMAGE` | 空 | `office.exec` |
| `TOOL_RESULT_OFFLOAD_ENABLED` / `_CHARS` / `_PREVIEW_CHARS` | `true` / `4000` / `400` | 所有工具的结果旁路 |
| `DATA_EGRESS_ENABLED` | `false` | `web_*`、模型调用的出网白名单 |

### 4.1 界面可配的三个开关（租户级运行时设置）

`RUNTIME_SETTINGS_ENABLED=true` 时，下面三个键可以在「设置 → 运行时设置」里改，
保存后立刻重新扫工具注册表，**不用重启**：

| 键 | 对应环境变量 | 效果 |
|---|---|---|
| `browser_enabled` | `BROWSER_ENABLED` | 打开即注册 14 个 `browser.*` |
| `skill_manager_tools_enabled` | `SKILL_MANAGER_TOOLS_ENABLED` | 打开即注册 5 个 `skill.*` |
| `web_search_provider` / `web_search_endpoint` | `WEB_SEARCH_PROVIDER` / `_ENDPOINT` | 配好即注册 `web_search`；密钥放 Secret `WEB_SEARCH_API_KEY` |

注册 ≠ 可用：这三个开关只解决第一道闸，策略仍然 deny-by-default。

## 5. 出厂工具目录

`services/tooling/core/catalog.py` 的 `BUILTIN_CATALOGS`（应用目录 = 覆盖
`agents.tool_names`）：

| 目录 | 工具 |
|---|---|
| 研发 | `git.status` `git.diff` `git.log` `git.stage` `git.unstage` `git.commit` |
| 数据 | `knowledge_search` |
| 联网 | `web_search`、`web_fetch` |
| 办公 | `office.exec` |
| 通用 | `current_time`、`echo`、`artifact.read` |

目录里引用了当前租户不存在的工具名时，播种会跳过它（不报错），
所以「联网」目录在没配搜索服务时只有 `web_fetch`。

## 6. 与 Octop 的差距（待建清单）

Octop 的清单见 `Octop/src/octop/infra/agents/settings/tool_catalog.py`（40 个）。
它多出来、我们确实缺的：

| 缺口 | Octop 名字 | 现状 |
|---|---|---|
| 工作区文件读写 | `ls` `read_file` `write_file` `edit_file` `glob` `grep` | ✅ 全部已补（`local_directory.*`，见 [tool-expansion-plan.md](tool-expansion-plan.md)） |
| 任务待办 | `write_todos` | ✅ 已实现（会话级持久化并逐轮注入，见方案 §5.2） |
| 结构化提问 | `ask_user_question` | ✅ 已补（暂停 → 回答 → 续跑；见 [tool-expansion-plan.md](tool-expansion-plan.md) §6.3） |
| 交付文件 | `send_file_to_user` | ✅ 已补（产物 → 下载链接；原生媒体块待前端） |
| Agent 管理与派活 | `agent_list` `ask_agent` | `agent_list` ✅；`ask_agent` 由 `spawn_subagent` 覆盖 |
| 定时任务 | `cronjob_*`（6 个） | ✅ 已补 list/create/update/delete（`run_now` 刻意不做） |
| 媒体生成 | `generate_image` / `generate_video` / `generate_3d` | 需求驱动 |
| 移动端 adb | `mobile_*`（6 个） | 不抄（与桌面 / Web 定位不符） |
| 环境文件 | `read_env_file` / `write_env_file` | 不抄（绕过 Secret 治理） |

两点设计差异值得借鉴：Octop 用 `CRITICAL_TOOLS`（`ls`/`read_file`/`glob`/`grep`/
`write_todos`/`task`）保证基础能力关不掉；用 `builtin_tool_available()` 按配置
条件挂载（没开记忆就不挂 `memory_*`）。我们目前只有「默认放行」，没有「不可禁用」。

## 7. 新增工具的检查清单

1. **先定执行方式**：能进程内做完就 `builtin`；碰文件系统 / 网络要写清边界。
2. **注册要幂等**：写成 `ensure_xxx_tools(db)`，已存在的行不覆盖（尊重管理员停用）。
3. **按配置门控**：没有依赖就不要注册，而不是注册后每次失败。
4. **默认放行只给只读**：写操作、能改外部状态的操作一律走策略显式授权。
5. **结果要能序列化**：`json.dumps` 失败的结果无法落库、无法旁路。
6. **失败信息要可行动**：告诉模型下一步换什么通道，不要只回「失败」。
7. **补三处**：`DEFAULT_ALLOWED_TOOLS`（如需默认放行）、降级看板 `CAPABILITIES`、
   本表与 `docs/features/README.md`。
8. **测试**：`backend/tests/tooling/`，至少覆盖「未配置不注册 / 配置后注册 /
   参数校验 / 越权拒绝 / 结果截断」。
