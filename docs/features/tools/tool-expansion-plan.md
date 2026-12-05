# 工具补齐方案（搬运 octop-harness）

> 状态：**分批实施完成**。P0（`ls` / `glob` / `grep` / `memory_get`）、
> P1（`write_todos` / `send_file_to_user`）、追加项（`local_directory.edit`、
> `agent_list`、`cronjob.*`）、P2（`ask_user_question`）均已实现。
> 关联：[tool-inventory.md](tool-inventory.md)（现有工具全量清单）、
> [web-search.md](web-search.md)、[browser-automation.md](browser-automation.md)

## 1. 为什么要补

复刻网站、跨文件改代码这类任务，模型必须先「看见」工作区：有哪些文件、入口在哪、
某个颜色/路由出现在哪里。现有工具只能读**已知路径**（`local_directory.read`），
没有列目录、没有按模式找文件、没有全文检索——模型只能猜文件名，猜错就重试，
轮次就是这么烧掉的。

octop / octop-harness 那边的工具更完整，但**不能整包搬**：它们是
`langchain_core.tools` + LangGraph + `deepagents` 的产物，依赖 `BackendWorkspace`
与 HITL 中断。我们的工具层是 `ToolDefinition` + 网关分支，只能按**契约**重写。

## 2. 搬运判定

| octop-harness / deepagents | 判定 | 说明 |
|---|---|---|
| `current_time` | ✅ 已搬 | 纯 stdlib；保留「星期由工具算好」的设计 |
| `ls` `glob` `grep` | ✅ 已搬（改写为 `local_directory.*`） | 语义对齐，根目录换成既有沙箱 |
| `read_file` `write_file` | ✅ 等价已有 | `local_directory.read` / `.modify` / `.create` |
| `edit_file` | ✅ 已搬（`local_directory.edit`） | 唯一命中校验 + 写前检查点 |
| `agent_list` | ✅ 已补 | Octop 宿主工具；派活前先看清有哪些 Agent |
| `memory_get` | ✅ 已搬 | 我们按 `id` 取整条，语义等价 |
| `write_todos` | ⏳ P1 | 没有会话级状态表，先做「回显 + 校验」，见 §5 |
| `send_file_to_user` | ⏳ P1 | 改成产物交付，需要前端渲染一种媒体块 |
| `ask_user_question` | ⏳ P2 | 需要新的「暂停并携带 payload」中断类型 + 审批页改造 |
| `web_fetch` / `web_search` | ✅ 已有 | 我们的版本带 SSRF 防护与出网审计 |
| `browser_use` | ❌ 不搬 | 已有 14 个细粒度 `browser.*`，单一包装反而丢信息 |
| `env_file` | ❌ 不搬 | 读写 `.env` 绕过 Secret 治理 |
| `media_generation` | ❌ 暂不 | 需要图像/视频供应商；与当前痛点无关 |
| `desktop_screenshot` | ❌ 暂不 | 需要 `mss` / ImageMagick；桌面端是 Tauri，另立项 |

## 3. 根目录与权限模型

文件工具全部落在**已有的本地目录沙箱**上（`services/tooling/local_directory.py`）：

- 根目录由 `LOCAL_DIRECTORY_CONFIG_FILE` 指向的授权目录决定，换目录即换根；
- 门禁在 `PolicyEngine`：`agent.local_directory_access ∈ {read, edit}` 且
  `local_directory_grant_key` 与当前配置一致，才放行；只读工具 `read` 即可，
  写工具要求 `edit`；
- 路径只接受**相对路径**，`_file_parts()` 拒绝 `..`、盘符、设备名、尾随空格等；
- **新增的 `ls`/`glob`/`grep` 只读，不打开文件内容以外的任何东西**，
  遍历时跳过符号链接与重解析点，命中结果再用既有 fd 打开方式读取，避免
  「列目录时安全、读文件时逃逸」的两套口径。

## 4. P0：只读文件工具（已实现）

三个工具都是 `read_only=true`、`execution_type=builtin`，随
`ensure_local_directory_tool()` 一起注册（配置了本地目录才出现）。

### 4.1 `local_directory.list`

```jsonc
{"path": ".", "depth": 2}   // depth 1..4，默认 1
// →
{"path": ".", "entries": [{"name": "src", "path": "src", "type": "dir", "size": 0}],
 "count": 12, "truncated": false}
```

- 只列**目录本身知道的名字**，不递归读内容；
- 上限：条目 500、深度 4；超限置 `truncated=true` 并给 hint，不静默截断。

### 4.2 `local_directory.glob`

```jsonc
{"pattern": "**/*.tsx", "limit": 200}
// →
{"pattern": "**/*.tsx", "matches": ["src/App.tsx"], "count": 1, "truncated": false}
```

- `pattern` 相对根目录，长度 ≤ 256，拒绝绝对路径与 `..`；
- 不跟随符号链接；命中数是硬上限，超了置 `truncated`。

### 4.3 `local_directory.grep`

```jsonc
{"pattern": "createBrowserRouter", "path": ".", "glob": "*.tsx", "max_results": 50}
// →
{"count": 2, "matches": [{"path": "src/main.tsx", "line": 12, "text": "…"}], "truncated": false}
```

- 正则模式，长度 ≤ 200；
- 跳过二进制（含 NUL 字节）、跳过 > 256 KB 的文件、最多扫描 500 个文件、
  总扫描字节 ≤ 8 MB；
- 每行返回截断后的文本（≤ 300 字符），行列号从 1 开始。

**失败语义**：目录未配置、路径非法、文件不是 UTF-8 时返回
`tool_execution_failed` + 可读原因，不抛栈。

## 5. P1：`memory_get` 与 `write_todos`

### 5.1 `memory_get`（已实现）

```jsonc
{"id": "mem_xxx"}
// → {"id": "...", "content": "...", "tags": [...], "created_at": "..."}
```

`memory_search` 只回摘要，需要原文时用它；查不到返回 `{"error": "未找到"}` 而不是异常。

### 5.2 `write_todos`（已实现：会话级持久化 + 每轮注入）

```jsonc
{"todos": [{"content": "探索原站", "status": "in_progress"}, {"content": "实现首页", "status": "pending"}]}
// → {"todos": [...], "counts": {"pending": 1, "in_progress": 1, "completed": 0}, "persisted": true, "hint": "..."}
```

清单落在 `conversations.todos`（JSON 列，迁移 `e8a1c2d3f4b5`），而不是 Run 上：
长任务会跨多次运行（审批续跑、用户追问），挂在 Run 上续跑就丢。

**每轮注入**：构建 system prompt 时把清单渲染成「## 当前待办」追加进去，
并计入上下文占用的 `todos` 分项（见 `services/conversations/todos.py`）。
这一步是必需的——工具结果会随历史一起被裁掉，只落库不注入等于没存。

没有会话可写的场景（定时任务、子运行）返回 `persisted=false`，
并在 hint 里明确「本次不会跨轮保留」，不让模型误以为下一轮还记得。

### 5.3 `cronjob.*`（已实现：list / create / update / delete）

```jsonc
{"prompt": "检查站点是否可访问", "schedule": "0 9 * * *", "name": "每日巡检"}
// → {"job": {"id": "...", "schedule": "0 9 * * *", "enabled": true, "next_run_at": "..."}, "hint": "..."}
```

- **作用域硬编码**：只能看/改当前 Agent 的任务，模型没有 `agent_id` 参数；
  别人的任务按「不存在」返回 404，不泄露存在性；
- **不做 `run_now`**：一次工具调用派生出整次运行（递归 + 计费 + 审批），
  属于人该点的按钮；
- **默认放行只到 `cronjob.list`**：创建/修改/删除会持续产生运行成本，
  必须管理员显式放行；
- 领域逻辑抽到 `services/scheduling/jobs.py`，与 REST 路由**共用一份**，
  避免「模型建的」和「人建的」出现两套校验与审计文案。

## 6. P1/P2：写操作与人工交互

### 6.1 `local_directory.edit`（已实现）

按文本片段替换，而不是整文件重写：

```jsonc
{"path": "src/App.tsx", "old": "旧的一行", "new": "新的一行", "all": false}
// → {"path": "src/App.tsx", "replacements": 1, "bytes_written": 1234, "hint": "…"}
```

- `old` 必须**唯一命中**；命中 0 处或多处都返回 409 并说明次数，
  让模型补上下文再试，而不是猜一处改（`all=true` 时全部替换）；
- 写入复用 `modify_local_file`：写前 checkpoint、`expected_text` 并发校验，
  所以「改了哪一行」仍可回滚；
- 大文件（> `MAX_BYTES`）由既有的 `_access_local_file` 拒绝。

### 6.2 `send_file_to_user`（已实现：产物链接交付）

```jsonc
{"artifact_id": "art_xxx", "note": "首页截图"}
// →
{
  "type": "image", "artifact_id": "art_xxx", "filename": "chart.png",
  "media_type": "image/png", "size": 2048,
  "download_url": "/api/v1/artifacts/art_xxx/download",
  "hint": "把 download_url 原样放进回复的 Markdown 链接里…"
}
```

**为什么先只收 `artifact_id`**：`local_directory` 只认 UTF-8 文本（≤128 KB），
发不了截图和 docx；而产物中心里的文件已经带租户隔离、级别继承与存储后端，
不需要再造一套路径沙箱。`path` 变体要等「二进制安全的本地读」，本轮不做。

**交付形态**：模型把 `download_url` 写成 Markdown 链接，用户点开即下载。
聊天里另有专用卡片（文件名 / 大小 / 备注 / 下载按钮），按钮走带鉴权的
`downloadArtifact`，不是裸链接。真正的内联媒体块（缩略图 / 播放器）仍需在
SSE 的 `tool.result` 里带媒体块，作为后续项。

### 6.3 `ask_user_question`（已实现：复用审批暂停）

不新增中断类型——**复用已有的审批暂停**：

1. 工具定义带 `requires_approval=true`；调用时网关落一条 `ToolApproval`，
   运行进入 `waiting_approval`（与普通 HITL 完全同一条路径）；
2. 问题就是这次调用的 `arguments`，`/approvals` 的「待处理」列表直接能看到；
3. `POST /api/v1/approvals/{id}/answer` 提交答案：**不执行工具本体**，
   而是构造 `ToolCallOutcome(result={"answers": [...]})` 从检查点续跑；
4. 暂停时那条 `ToolInvocation` 会从 `pending_approval` 更新为 `succeeded`，
   否则调用记录会永远停在一个假状态；
5. 没有交互通道时（被通用 `/approve` 批准、headless）返回兜底文案：
   「自行选默认值并说明假设，不要重试」。

前端：`ApprovalPanel` 对 `ask_user_question` 渲染选项按钮 + 自由输入，
提交走 `api.answerApproval`；其他审批保持原样。

**子代理暂停（已支持冒泡）**：子运行触发暂停时，父运行也暂停在**同一次**
`spawn_subagent` 调用上（子 Run 记 `parent_run_id`，迁移 `f1c2d3e4a5b6`）。
审批端点先续跑子运行，再把子运行的最终回答作为这次 spawn 的结果续跑父运行；
子任务被拒 → 用失败结果续跑父运行；审批超时 → 子、父两条运行一起失败
（`subagent_approval_expired`），不会留下永远等不到结果的父运行。

**限制**：同一批 tool_calls 里必须只有一个 `spawn_subagent`，多个同时暂停时
无法只回填一个结果（会让另一个被重新派生），此时父运行标记
`subagent_unresumable` 失败。

## 7. 验收

| 层级 | 断言 |
|---|---|
| 单元 | 三个文件工具的边界：`..`/绝对路径/符号链接/超大文件/二进制/超上限 |
| 网关 | 未配置本地目录 → 工具不注册；`access=read` 时写工具不可见 |
| 回归 | `tests/execution/test_local_directory.py`、`tests/tooling` 全绿 |
| 文档 | 本文件与 `tool-inventory.md` 同步；新增工具进 `DEFAULT_ALLOWED_TOOLS` 的必须说明理由 |

## 8. 明确不做

- **不引入 `deepagents` / `langchain`**：为了 6 个工具把整个运行时换掉，代价远大于收益；
- **不做通用 shell**：`execute` 类工具会把现有 Docker 执行器的边界绕过去；
- **不把工作区做成虚拟文件系统**：先复用桌面端授权目录，等 Web 端有真实需求再谈。
