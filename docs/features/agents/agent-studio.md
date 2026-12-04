# Agent Studio

> 对标：V1.0 路线图里的 Agent Studio；状态：**已实现**（2026-12）。
> 代码：`frontend/src/features/studio/AgentStudio.tsx`（+ `studio.css`、`AgentStudio.test.tsx`），
> 路由 `/studio`，侧栏「Agent 配置 → Agent Studio」。

## 1. 问题

Agent 的「改配置 → 验证 → 发布」原本分散在四个地方：

- `Agent 管理` 的抽屉里改名称、模型、提示词、技能、凭据；
- `工具与策略` 页看这个 Agent 到底被放行了哪些工具；
- 版本历史藏在同一个抽屉的二级弹窗里；
- `对话` 页另选会话发消息，才能知道改完是否能跑。

结果是一个很常见的循环：改提示词 → 切到对话 → 发现用了没保存的旧配置？
→ 切回列表 → 存版本 → 再切去发布。每次切换都丢上下文，而且**没有任何一个页面
能回答「这一版现在能不能上线」**。

## 2. 根因

不是缺一个按钮，是**把同一件事的三个阶段拆成了三个页面**：

```text
配置（声明 Agent 是什么）
   → 验证（用真实运行看它实际怎么回答）
      → 发布（把验证过的那一版变成线上）
```

三个阶段共享同一个对象（Agent）和同一份配置，却各自维护自己的加载、错误与刷新逻辑。
另外「编辑中的草稿」与「运行时的配置」是两份数据，如果没有明确规则，用户会把
「改了但没保存」误认为「改了但没生效」。

工作流画布解决的是**多节点编排**，与单个 Agent 的调参不是一回事。Studio 不重写它，
而是把同一份画布**嵌进「编排」分区**，并按当前 Agent 过滤相关定义（见 §3.7）。

## 3. 方案

### 3.1 一页三栏

```text
┌──────────┬──────────────────────────────────┬────────────────────┐
│ Agent 列表│ 配置（七个分区）                  │ 预览 / 最近运行     │
│ 搜索/新建 │ 身份 / 模型与提示词 / 技能与凭据    │ 真实 SSE 对话       │
│          │ 工具与策略 / 组成图 / 编排 / 版本发布│ Run + RunEvent     │
└──────────┴──────────────────────────────────┴────────────────────┘
```

「组成图」与「编排」需要整块画布宽度，进入这两个分区时右栏预览会收起
（`.studio.is-wide`）；回到配置分区自动恢复。

- **左栏**只做选择：按名称/模型搜索、切换、新建。选中态写进 URL
  （`/studio?agent=<id>`）并同步全局 `activeAgentId`，刷新、收藏、从聊天页回来都不丢。
- **中栏**是唯一的编辑面：七个分区共用一份 `StudioDraft`，顶部显示
  「已保存 / 未保存：名称、模型」并给出还原与保存。差异按**字段**算，不按字符串整包比较；
  技能与凭据按集合比较，顺序变化不算改动。头像、欢迎语、快捷提示也在「身份」分区里，
  不用再去「Agent 管理」抽屉。
- **右栏**是验证面：预览用 `POST /conversations/{id}/messages/stream` 走完整运行时
  （模型、技能、工具、策略、审计），不是前端拼的假回复；「最近运行」列出该 Agent
  最近 8 次 Run，点开再取 `RunEvent`，排查「刚才那次为什么失败」不用跳页。

### 3.2 预览只用已保存配置

这是本功能唯一一条硬规则：

```text
草稿 ≠ 运行时配置
预览 / 运行 → 后端读取 agents 表的当前行（或已发布快照）
```

所以有未保存改动时，预览顶部常驻「配置未保存：预览仍使用已保存的配置」，
保存成功的 toast 明确说「右侧预览从现在起使用新配置」。这样不会出现
「我明明改了提示词，模型却没变」的误判，也不会为了预览而隐式落库。

### 3.3 复用既有接口，只扩展 PATCH 字段

Studio 没有新建端点，全部落在已有接口上：

| 用途 | 接口 |
|---|---|
| 列表 / 新建 / 改名 / 呈现层 | `GET/POST /agents`、`PATCH /agents/{id}` |
| 头像 | `PUT/DELETE /agents/{id}/avatar` |
| 技能 / 凭据 | `GET /skills`、`GET /secrets` |
| 模型目录 | `GET /models/enabled`（不可用时允许手填模型名） |
| 工具可用性 | `GET /agents/{id}/tools` |
| 预览 | `POST /agents/{id}/conversations`、`POST /conversations/{id}/messages/stream` |
| 运行检查 | `GET /runs?agent_id=`、`GET /runs/{id}/events` |
| 版本 / 发布 | `GET/POST /agents/{id}/versions`、`GET/POST/PATCH/DELETE /agents/{id}/releases*`、`.../promote` |

`AgentUpdate` 增加了 `welcome_message` 与 `quick_prompts` 两个字段（见 §3.6），
其余语义完全沿用既有实现：首发必须 stable、canary 上限 99%、按 `conversation_id`
稳定分流、发布后线上以快照为准。Studio 只是把入口放到调参现场。

### 3.4 按需加载，避免请求风暴

进页面本来会同时拉技能、凭据、模型、工具、运行五份数据。现在：

- 技能/凭据/模型只在挂载时各取一次（模型目录失败不阻塞手填）；
- **工具**切到「工具与策略」才查；
- **运行**切到「最近运行」才查；
- 版本与发布切到「版本与发布」才查。

这不只是省请求：SQLite 单写者下，一进页面并发五连发会把认证时的
`password_sessions.last_used_at` 更新挤成写锁竞争。顺手修了认证侧的真正根因：
`PasswordAuthService.authenticate` 原先是 `flush()`，写锁一直握到请求结束；
现改为与 `ApiKeyService.authenticate` 一致的**认证阶段 `commit()`**，
认证时没有其他待写数据，提前提交不会破坏业务事务。
见 `backend/app/services/identity/password_auth.py`。

### 3.5 响应式

- `>1180px`：三栏并排，三栏各自滚动；
- `≤1180px`：变成「Agent 横条 + 配置 + 预览」三行，预览固定约 40vh；
- `≤720px`：Agent 条进一步压缩，发布/工具卡片改为竖排。
420px 宽度已用 Playwright 实测无横向溢出。

### 3.6 呈现层也归 Studio

头像、欢迎语、快捷提示此前只能回「Agent 管理」抽屉改，导致调一个 Agent 仍要跳页。
现在「身份」分区直接提供：

- **头像**：上传 / 移除，走既有 `PUT/DELETE /agents/{id}/avatar`；
  服务端仍按魔数 + Pillow 校验 PNG/JPEG/WebP、256 KB 与边长上限，前端不做第二套判定。
- **欢迎语**：聊天空态显示在 Agent 名字下的一句文本，最多 4000 字。
- **快捷提示**：最多 12 条，每条 `title` / `prompt` 必填，`icon` / `color` 可选；
  空行在保存时被过滤，半截行（只填标题或只填内容）直接 422 前拦下。

后端 `AgentUpdate` 新增：

```python
welcome_message: str | None = Field(default=None, max_length=4000)
quick_prompts: list[QuickPromptWrite] | None = Field(default=None, max_length=12)
```

`QuickPromptWrite` 只收 `title / prompt / icon / color` 四个字段，**不接受任意 JSON**——
Agent 配置不是自由存储，未知字段会被 Pydantic 拒绝。

**为什么不进版本快照。** 这三个字段只影响呈现：回滚配置是为了恢复「Agent 怎么回答」，
不该把用户后来改过的欢迎语、头像一起带走。因此保存它们时 `changed_fields` 为空，
不会产生自动版本；`agent_versions.snapshot_of` 也不包含这些字段。
测试 `test_presentation_fields_persist_without_creating_a_version` 钉住这条性质。

「Agent 管理」的编辑抽屉不再重复渲染头像上传控件，只保留一个跳到
`/studio?agent=<id>` 的链接——同一字段只有 Studio 一个编辑入口。

### 3.7 编排：嵌入现有工作流画布

Studio 不复制工作流编辑器，直接挂载 `WorkflowsPanel`（`embedded` 模式）：

- **只显示相关定义**：递归扫描 spec 里任意层级的 `agent` 字段（`nodes[]`、
  loop 的 `step`、子流程……），命中当前 Agent 的**名称或 id**才留在列表里。
  DSL 用名字引用 Agent，所以同名 Agent 会共享关联——这是引用方式本身的边界，
  不是过滤 bug。
- **新建时预填当前 Agent**：`sampleSpec` 的 agent 节点直接用当前 Agent 名称，
  新建完就是一条引用它的流程；切 Agent 时用 `key={agent.id}` 重挂载，
  避免上一条草稿串到下一个 Agent。
- **画布延迟挂载**：`WorkflowsPanel` 在「画布」页签第一次打开时才挂载
  `WorkflowCanvas`。原因是 React Flow 在 `hidden` 容器里量不到尺寸，
  `fitView` 会把节点全叠到 0,0；挂载后保持不卸载，切页签不丢未保存的拖动。
- 示例定义补了 `position`，首次打开就能看到分散的三节点，而不是三个叠在一起的卡片。
- 画布、保存、校验、执行、审批全部沿用原实现；Studio 只加过滤与容器宽度。

### 3.8 组成图：Agent 由什么组成

「组成图」分区用 React Flow 画一张**只读**星形图：

```text
Agent ──> 模型
      ──> 系统提示词（字符数 + 首行）
      ──> 技能（数量 + 前三个名字）
      ──> 工具（已放行且启用的数量 + 前三个名字）
      ──> 凭据（数量 + 前三个名字）
      ──> 快捷提示（条数 + 前三个标题）
```

- **语义**：一条边 = 「Agent 引用 / 启用这一项」。节点是配置项，不是执行步骤；
  执行顺序仍然只由工作流画布表达。
- **读当前草稿**：模型、提示词、技能、凭据、快捷提示都读 `StudioDraft`，
  改了没保存也能先看到结构变化；工具来自 `GET /agents/{id}/tools`（已保存的策略）。
- **工具节点据实显示**：工具清单是异步拿到的，而 Agent 可以随时切换。
  清单没到手时节点写「加载中」、查失败时写「加载失败」，**不写「0 个已放行」**——
  那会被读成「这个 Agent 没有工具」。同理，切换 Agent 后到新清单回来之前，
  图上不保留上一个 Agent 的清单（清单在状态里带着 `agentId`，
  只有属于当前 Agent 时才拿去渲染）。
- **可导航**：点节点跳到对应分区（模型/提示词 → 「模型与提示词」，
  技能/凭据 → 「技能与凭据」，工具 → 「工具与策略」，快捷提示 → 「身份」）。
- **只读**：不支持拖拽改结构、连线或删除；这些动作必须在真正的表单/策略页完成，
  避免出现「图上下掉了技能但保存没落到版本」的第二套写路径。

## 4. 边界（明确不做）

- **不重写工作流引擎**：Studio 嵌入的是同一个 `WorkflowsPanel` 与同一份
  `Workflow` 数据；节点类型、校验、checkpoint 与执行语义都不在这里。组成图也
  不是编排图：它只描述单个 Agent 的配置组成，不能连线执行。
- **不做自动保存 / 提示词 diff**：保存是显式动作；版本历史已能看字段级变更。
- **不做模型 A/B**：一次预览只跑当前配置；对比模型请建两个 Agent。
- **预览就是普通会话**：对话会出现在聊天页的会话列表里，不做隐藏会话或临时沙箱。
  需要隔离时用「新会话」按钮换一条。
- **审批仍走审批页**：预览里工具等待人工审批时只提示并给出入口，不在 Studio 内批准。
- **不引入新的权限模型**：只读角色能看全部配置与预览（预览发送需要 `write:agents`，
  因为会创建会话并触发生成），保存/发布沿用服务端 RBAC 校验。

## 5. 验收与测试

自动化：

- `frontend/src/features/studio/AgentStudio.test.tsx`：草稿默认值、字段差异、
  集合比较、欢迎语/快捷提示差异、新建无基线；空态入口；有 Agent 时七个分区、
  预览/运行页签与呈现层控件都在。
- `frontend/src/features/studio/AgentStudio.preview.test.tsx`：点「发送」真的调用
  `sendMessageStream`；中文输入法 `isComposing` 时按 Enter 不发送。
- `frontend/src/features/studio/AgentCompositionGraph.test.ts`：根节点 + 六类配置、
  只统计已放行且启用的工具、提示词字符数、节点跳转目标；工具清单未到 / 失败时
  节点显示「加载中」「加载失败」而不是「0 个已放行」。
- `frontend/src/features/studio/AgentStudio.tools.test.tsx`：切换 Agent 时，
  组成图拿到的是**当前** Agent 的工具清单——新清单未返回或加载失败都不保留
  上一个 Agent 的工具名。
- `frontend/src/features/workflows/workflowFilter.test.ts`：按名称/id 匹配、loop
  step 递归、字符串不算引用、循环引用不死循环。
- `npm run build`（`tsc -b && vite build`）通过；全量 `vitest` 通过。
- `backend/tests/agents/test_agent_versions.py` 新增：呈现层字段持久化但不产生版本、
  可清空、快捷提示的半截行 / 超量 / 显式 null 被 422 拒绝。
- `backend/tests/identity/test_auth.py` 在认证 `commit` 改动后全绿。

浏览器实测（mock 后端 + 真实前端，Playwright）：

1. 登录 → 新建 Agent → 打开 Studio；
2. 填欢迎语、添加快捷提示、上传头像 → 保存 → 右侧空态立即显示新引导；
3. 刷新页面后三个字段仍在（确认落库，不只是前端状态）；
4. 预览发消息，拿到真实流式回答，`Run` 出现在「最近运行」；
5. 「组成图」渲染 7 个节点，点「模型」跳到「模型与提示词」；
6. 「编排」只列出引用当前 Agent 的工作流；新建一条 → 定义列表出现、画布渲染三节点；
7. 改名保存 → 顶部回到「已保存」，左栏同步改名；
8. 「版本与发布」自动版本可见，手动「存一版」版本数增加；
9. 420px 宽度下三行布局可用、无横向溢出。
