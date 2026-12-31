# 斜杠命令

> 对标：Octop 的斜杠命令（`infra/gateway/slash`、`api/routers/slash`，见 octop-feature-inventory §8「网关与多渠道」）
> 状态：**已实现**（服务端命令目录 + `/status`、`/memory`、`/compact` 执行；
> 新前端已接回目录与结果卡片，见 [chat-slash-commands.md](chat-slash-commands.md)；
> webhook / IM 通道支持 `action="server"` 的命令，见 §3.4）。
配套：[API 契约](../../api-contract.md)、[用量报表](../operations/usage-report.md)、[技能管理界面](../tools/skills-ui.md)。

## 1. 问题：聊天中间什么都得靠「切视图」

平台的视图很多（对话 / Agent / 技能 / 工具 / 运行 / 审计 / 记忆 / 知识库 /
用量 / 产物），但**切换视图要离开对话**。于是这些常见动作全都变成了「先跳走、再找、再跳回来」：

| 想做的事 | 现在的路径 |
|---|---|
| 看这次会话花了多少 token | 对话 → 用量 → 找到这个 Agent |
| 确认这个 Agent 挂了哪些技能 | 对话 → Agent → 找那个 Agent |
| 把会话模式从 craft 改成 plan | 对话 → 右上角模式开关（这个还行） |
| 看看 Agent 记住了什么 | 对话 → 记忆 → 找这个 Agent 的记忆 |

而且**没有一处能列出「这个平台到底能做什么命令」**。用户不知道有哪些能力，
只能一个个视图去点。

## 2. 根因

### 2.1 命令要分清「在哪儿执行」

一条命令可能有两种执行位置：

- **client**：在浏览器里就地做——新建会话、切模式、切视图。**不发请求**，
  不产生延迟，也不消耗 token。
- **server**：要回服务端取数据——列记忆、看运行状态。这些数据在服务端，
  浏览器拿不到。

如果命令目录不标这一层，用户就不知道一条命令**会不会联网、会不会花钱**；
实现方也只能靠猜。两端都要靠猜的接口，迟早对不上。

所以每条命令都带一个 `action` 字段。

### 2.2 目录放服务端，而不是前端写死

命令是**平台能力**，不是某个界面的私有功能。目录放在服务端有三重好处：

1. **单一真相源**：前端的菜单、`/help` 的输出、将来的 webhook 通道与 CLI
   读的是同一份，不会各自漂移。
2. **能扩展**：Octop 的斜杠命令同时服务 IM 通道、CLI 与仪表盘，靠的就是
   目录在服务端。我们先把地基打好。
3. **前端不背业务知识**：前端只负责渲染与分发。

### 2.3 命令不能吃掉用户的输入

一个常见的坑是把「以 `/` 开头」当成「这是一条命令」。那用户打一个
`/usr/bin/env`、或者把 `/hepl` 打错一个字母，消息就凭空消失了。

所以规则是：

> **认识才算命令，不认识就当普通消息。**

解析时按命令名或别名匹配；匹配不上就返回「不是命令」，输入照常发出去。

### 2.4 默认只读；只有 `/compact` 会写、会花钱

服务端这一侧的默认形态是**只读且不调模型**：

- 不调模型 → **不产生 token 消耗**。用户在输入框里敲 `/status` 不该被计费；
- 只读 → 用 `read` 权限即可，也不会和别的接口抢状态。

唯一的例外是 `/compact`：它要把历史压成摘要，必然调一次模型并写
`conversation.summary`。因此它单独标了 `write=True`，要求 `write:agents`，
并且**仍然走网关**（配额、熔断、兜底都生效）——不另开一条绕过计量的暗路。

改状态的命令（新建会话、切模式）走各自的既有 REST 接口，斜杠命令只是它们的
另一个入口。**不另开一条写路径**——同一件事有两套语义，迟早对不上。

## 3. 方案

### 3.1 后端：目录与执行

**`backend/app/services/conversations/slash.py`**

- `CATALOG`：命令目录。每条含 name / aliases / usage / description /
  category / action / handler；
- `spec_for(name)`：按名字或别名取命令（带不带前导斜杠都行）；
- `parse(text)`：解析成 `(命令, 参数)`，不认识返回 `(None, "")`；
- `execute_server_command(...)`：执行服务端命令。

目录（v1）：

| 命令 | 别名 | 执行位置 | 作用 |
|---|---|---|---|
| `/help` | | client | 列出全部命令 |
| `/new` | | client | 新建会话 |
| `/mode <ask\|plan\|craft>` | `/ask` `/plan` `/craft` | client | 切会话模式 |
| `/agent` | | client | 打开 Agent 管理 |
| `/skills` | | client | 打开技能管理 |
| `/audit` | | client | 打开审计视图 |
| `/usage` | | client | 打开用量报表 |
| `/memory` | | server | 列出当前 Agent 的长期记忆 |
| `/status` | | server | 当前会话与最近一次运行的概况 |
| `/compact` | | server（write） | 立即压缩会话历史（**会调用一次模型**） |

**接口**

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/slash/commands` | read | 命令目录 |
| POST | `/slash/execute` | read（`write=True` 的命令要 write:agents） | 执行一条**服务端**命令 |

`/slash/execute` 的 body：`{ command, args?, conversation_id? }`；
返回 `{ command, title, content, data }`。

- `content` 是给人看的正文，`data` 是给程序用的结构化结果。两个都要：
  正文让人不用解析，结构化结果让界面能进一步处理（比如把记忆渲染成表格）。
- 未知命令 → 404；客户端命令 → 422（"这个在前端执行"）；缺会话 → 422；
  会话不存在 → 404。
- 执行写审计（`slash.execute`）。

**两个刻意的口径**

1. `/memory` 列的是 **Agent 级 + 租户级**记忆，与运行时注入的范围一致。
   少列租户级记忆会让人以为「模型根本没记住这条」——而它其实记住了。
2. `/status` 里 token 一栏要**如实区分「没上报」和「上报为 0」**。
   模型没报 usage 时写「未上报」，不写 0。写成 0 就是把「不知道」说成「没用」。

### 3.2 前端：输入框里的命令菜单

> 合并上游重写后，新前端已接回服务端目录与结果卡片：
> `frontend/src/features/chat/slash/slashCommands.ts` 负责目录（服务端为主、内置两条兜底），
> `ChatPanel` 负责渲染卡片。命令面板与分发见 [chat-slash-commands.md](chat-slash-commands.md)。

在对话输入框里：

- 输入 `/` → 上方弹出命令菜单（按名字/别名前缀过滤）；
- `↑` `↓` 选择，`Enter` 选中（**填进输入框**，不立刻执行）；
  `Esc` 取消命令（去掉开头的斜杠，剩下的话还能当普通消息发出去）；
- 选中的命令填进输入框后，再按一次 `Enter` 才执行——
  统一成「先填、再执行」，用户不用记哪些命令会立刻生效。

**执行分发**

- `action === "client"` → 在浏览器里就地做（新建会话、切模式、切视图）；
- `action === "server"` → `POST /slash/execute`，把 `title` + `content`
  渲染成一张**结果卡片**。

结果卡片**不是会话消息**：它不进对话记录，也不写进 `messages` 表。
命令结果混进对话记录，会让下一轮的上下文里多出「用户问了一下用量」这种噪音。

### 3.3 前端：命令结果卡片

结果卡片由 `frontend/src/features/chat/slash/SlashResultCard.tsx` 渲染在**消息流末尾**：
卡片带命令名、标题、正文与时间；`/compact` 显示压缩前后字符数与节省量，
`/status` 显示运行状态/耗时/token，`/memory` 把记忆列成表格；
不认识的命令落到可折叠的 JSON。换会话时清空——上一个会话的命令结果留在
新会话里只会让人困惑。

卡片**不是会话消息**（不写 `messages` 表），但会随 store 一起进内存；
刷新页面后卡片消失，这是有意的：可重放的事实走运行/审计，不靠卡片当记录。

### 3.4 渠道侧命令

**通道里只支持 `action="server"` 的命令。**

判定点在 `backend/app/services/channels/core.py` 的 `handle_inbound()`：
**会话解析之后、调模型之前**。通道会话是按 `ChannelLink` 隐式绑定的，
而服务端命令（`/status`、`/memory`）都要一个会话才有意义。

| 通道里收到的输入 | 行为 |
|---|---|
| 只读的服务端命令（`/status`、`/memory`） | 直接执行，回复命令正文；**不跑模型**（没有 Run、没有 token 消耗） |
| 客户端命令（`/new`、`/mode`…） | 回「命令 /xxx 只能在 Web 界面使用。」 |
| 写命令（`/compact`） | 回「命令 /compact 会写数据并调用模型，请在 Web 界面使用。」 |
| 不认识的斜杠文本 | 当普通消息发给模型（命令不能吃掉用户的输入） |

- 回复推送复用现有的 `adapter.send`（`webhook.py`），不另开投递路径。
- 审计：写 `slash.execute`，actor 为 `channel:{channel_id}`。
- **为什么写命令在通道里直接拒**：通道没有 principal 可校验 `write:agents`，
  与其放行一条会调模型、会烧配额的暗路，不如明确拒掉并指路到 Web 界面。
- **幂等**：平台回调有 `ChannelEvent` 唯一约束（`webhook.py`），同一条消息
  重试只回一次；通用 webhook（`/channels/webhook/messages`）**没有幂等键**，
  去重要靠调用方。

## 4. 边界

| 边界 | 处理 |
|---|---|
| 未知命令 | 当普通消息发出去，输入不会被吃掉 |
| 客户端命令发给服务端 | 422，明说"在前端执行" |
| 服务端命令缺会话 | 422，明说要先打开一个会话 |
| 会话不属于本租户 | 404（不泄露 id 是否存在） |
| `/mode` 参数不合法 | 不切模式，给出用法与可选值 |
| `/mode` 指向当前模式 | 现有 `changeMode` 直接返回，不重复写库 |
| 模型没上报 token | 写「未上报」，不是 0 |
| 记忆超过 20 条 | 只列最近 20 条，并说明"最多列 20 条" |
| 租户级记忆 | 与 Agent 级一起列出（与运行时注入范围一致） |
| 其他 Agent 的记忆 | 不列 |
| 命令目录为空 | `/help` 显示"（命令目录为空）"，不报错 |
| 命令执行失败 | 走统一的错误提示，不吞异常 |
| `/compact` 没有新历史 | `data.compressed=false`，不调模型、不写摘要 |
| `/compact` 的 Agent 已删除 | 404，不硬造一个空 Agent |
| 只读角色执行 `/compact` | 403（会写摘要并消耗 token，要求 `write:agents`） |
| 通道里发客户端命令 | 回「该命令只能在 Web 界面使用」，不跑模型 |
| 通道里发写命令（`/compact`） | 回「请在 Web 界面使用」，不跑模型、不消耗配额 |
| 通道里发不认识的斜杠文本 | 当普通消息发给模型 |
| 平台回调重复投递同一条命令 | 只回一次（`ChannelEvent` 唯一约束） |

## 5. 明确不做

- **不做「/compact 之外的压缩入口」**。手动压缩只此一条，且只压
  「最近 `context_summary_keep_messages` 条之外」的历史，与自动摘要共用
  `conversation.summary` / `summary_message_count` 这套状态。
- **通道里只做 `action="server"` 的命令**。客户端命令（新建会话、切模式、切视图）
  要操作界面，通道里没有界面可操作，只回一条「只能在 Web 界面使用」；
  写命令（`/compact`）要调模型、消耗配额，通道里没有权限上下文可校验，同样拒掉。
  见 §3.4。
- **不做改状态的斜杠命令**。新建会话、切模式这些走既有 REST 接口，
  斜杠命令只是入口，不另开写路径。
- **不做命令的别名之外的参数解析**。`/mode` 只认一个位置参数，
  不做 `--flag` 风格。
- **不做命令历史**（↑ 翻上一条命令）。浏览器的历史由浏览器管，
  应用里再存一份就是第二份真相。
- **只做粗粒度权限**：只读命令要 `read`，会写/花钱的命令（`/compact`）要
  `write:agents`；不做逐命令的自定义权限点。
- **不在服务端执行客户端命令**。见 §2.4。

## 6. 实现位置

| 关注点 | 位置 |
|---|---|
| 命令目录与执行 | `backend/app/services/conversations/slash.py` |
| 接口 | `backend/app/api/v1/conversations/slash.py` |
| DTO | `backend/app/schemas/dto.py`（`SlashCommandRead` / `SlashCommandListRead` / `SlashExecuteRequest` / `SlashExecuteResult`） |
| 路由注册 | `backend/app/main.py` |
| 渠道侧命令 | `backend/app/services/channels/core.py`（`handle_inbound` → `_handle_slash_command`） |
| 前端目录（服务端为主 + 内置兜底） | `frontend/src/features/chat/slash/slashCommands.ts` |
| 客户端命令的落地计划 | `frontend/src/features/chat/slash/slashCommands.ts`（`planSlashCommand`） |
| 结果卡片 | `frontend/src/features/chat/slash/SlashResultCard.tsx` + `slash-card.css` |
| 执行与卡片状态 | `frontend/src/stores/chat/index.ts`（`executeSlash` / `slashResults` / `clearSlashResults`） |
| 前端 API | `frontend/src/api.ts`（`listSlashCommands` / `executeSlashCommand`） |

## 7. 测试

后端 `backend/tests/conversations/test_slash.py`（31 条）：

- 目录：列出命令；每条都说清用法、说明、分类与执行位置；别名不重复；
- 解析：空串、普通文本、`/usr/bin/env`、拼错的 `/hepl` 都**不是**命令；
  `/mode plan` 能拆出参数；别名能解析；不带斜杠不解析；
- 执行边界：未知命令 404；客户端命令 422；缺会话 422；会话不存在 404；
  viewer 也能执行（只读命令）；
- `/status`：报出会话信息；没跑过时说「还没有运行过」；跑过时报出状态；
  **模型没上报 token 时写「未上报」且 `data.run.prompt_tokens` 是 null**；
- `/memory`：空时说明没有记忆；Agent 级与**租户级**都列；别的 Agent 的不列；
- `/compact`：压缩「最近 keep 条之外」的历史并写回 `summary` /
  `summary_message_count`；没有新历史时 `compressed=false` 且不调模型；
  viewer 执行 → 403；
- 审计：写 `slash.execute`，且**断言动作名本身**（前缀匹配会把
  `slash.executed` 也算进来）；
- 租户隔离：别人的会话 → 404。

前端 `frontend/src/features/chat/slash/slashCommands.test.ts`（7 条）、
`slashPlan.test.ts`（7 条）与 `SlashResultCard.test.tsx`（4 条）：
目录合并/别名、参数切分、客户端命令的落地计划（`/mode` 带参数与别名、
参数不合法就不切、四个「切视图」命令各去各的页面、服务端命令不在浏览器里就地做）、
卡片渲染（`/compact` 指标、`/memory` 表格、未知命令落到 JSON）。

e2e（`frontend/e2e/smoke.py`）：输入 `/` 弹出菜单 → 从菜单选 `/help`
→ `/status` 返回会话概况 → `/mode plan` 真的切了模式。

渠道侧 `backend/tests/integrations/test_channel_slash.py`（11 条）：

- 只读的服务端命令（`/status`、`/memory`）在通道里直接执行，回复命令正文，
  **没有 Run 记录**（不跑模型、不消耗 token）；
- 两次命令落在同一个隐式绑定的会话上；
- 审计写 `slash.execute`，actor 是 `channel:{channel_id}`；
- 平台回调重复投递同一条命令**只回一次**（`ChannelEvent` 唯一约束）；
- 客户端命令与写命令在通道里**明确拒**（「只能在 Web 界面使用」），不跑模型；
- 不认识的斜杠文本照常发给模型；
- 通用 webhook（无幂等键）同样执行服务端命令，普通消息不受影响。

### 负例验证

把「未知命令不再报 404」「客户端命令不再被拒」「缺会话的校验被跳过」
「token 没上报时写成 0」「`/memory` 漏掉租户级记忆」
「`/memory` 把别的 Agent 的记忆也列出来」
「未知命令也被认成命令」「执行命令不写审计」
「跨租户返回 403 而不是 404」「`/compact` 不要求 write 权限」
→「通道里的命令跑起了模型」「通道里放行了 `/compact`」
逐个改坏一次，确认对应用例真的会红。
