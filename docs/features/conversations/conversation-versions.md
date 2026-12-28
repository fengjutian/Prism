# 会话历史版本化

> 对标：Octop `infra/history` 的线程版本化历史（见
> [octop-feature-inventory.md](../planning/octop-feature-inventory.md) §1 的 🟡 行）。
> 状态：**已实现**（自动存版 + 手动存版 + 查看 + 按快照恢复；默认保留最近 20 版；
> 前端：会话头部的「历史」抽屉）。
> 设计稿：[gap-closing-plan.md](../planning/gap-closing-plan.md) §1.2。

## 1. 问题

消息表只有「当前状态」：`messages` 没有 version、没有软删除，`conversations`
也只有摘要。于是「这个会话在第 3 轮时长什么样」无处可查——
用户想回到某个节点只能靠分叉，而分叉只能从**现在**的某条消息切，
切出来的分支也不带「当时」这个语义。

审计链能证明「改过」，但不能让人**改回去**。

## 2. 根因

不是「缺一个撤销按钮」，而是**消息表没有时间维度**：

1. `messages` 只有 `(role / content / created_at)`，没有版本号也没有父版本指针，
   「第 N 轮时的会话」在数据层根本无法表达；
2. `conversations.summary` / `summary_message_count` 与消息列表是**两份独立状态**，
   只存消息就会丢掉「前 N 条已被摘要覆盖」这个事实；
3. 消息是**只追加**的（没有软删除、没有就地改写），
   所以「回到某个时刻」在语义上等价于「拿那时的内容另开一段」，
   而不是「把现在的表改回去」。

第 3 点决定了恢复的形状：只能新建，不能覆写。

## 3. 方案

### 3.1 存什么

`conversation_versions` 一版一行，存**全量 JSON 快照**：

```json
[{"role": "user", "content": "…", "created_at": "2026-12-03T06:39:57.123456+00:00"}]
```

排序按 `(created_at, id)`：Mock provider 下两条消息可能落在同一微秒，
只按时间排序结果不稳定（`backend/app/services/conversations/conversation_history.py` 的
`list_messages()`）。

`summary` / `summary_message_count` 与快照**同版本存**：
只存消息不存摘要覆盖范围，恢复出来的会话会出现「摘要覆盖了不存在的消息」。

不做增量链：回溯要重放，复杂度换不来收益。空间靠**限量**：
`CONVERSATION_VERSION_RETENTION`（默认 20，`<=0` 关闭版本化）只保留最近 N 版。

### 3.2 什么时候存

- **自动**：每轮对话落库后由运行时存一版（`source=auto`，带 `run_id`）。
  挂接点在 `backend/app/services/agents/runtime/agent_runtime.py` 助手消息 commit 之后，
  **一轮只写一版**（不在每个事件上写）。快照失败只记日志，**不影响已经成功的运行**。
- **手动**：`POST /conversations/{id}/versions`，可带一句备注（`source=manual`）。

### 3.3 恢复 = 新建会话

恢复**不覆写原消息表**：覆写会破坏「历史即真相」与审计链，也让误点无法挽回。
实现是拿快照复制出一个新会话（标题带 `(恢复 vN)`），原会话一个字段都不改。

复制走 `backend/app/services/conversations/conversation_fork.py` 共用的公共路径
（`backend/app/services/conversations/conversation_history.py` 的 `snapshot_messages()` /
`write_messages()`）：分叉与恢复因此是同一套复制语义。

### 3.4 接口

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/v1/conversations/{id}/versions` | `read` | 版本列表（新→旧，**不含快照正文**） |
| GET | `/api/v1/conversations/{id}/versions/{version}` | `read` | 单版详情（含 `snapshot` 与摘要状态） |
| POST | `/api/v1/conversations/{id}/versions` | `write:agents` | 手动存版，body `{label?}` |
| POST | `/api/v1/conversations/{id}/versions/{version}/restore` | `write:agents` | 按快照新建会话，返回新会话 |

审计：`conversation.version.created` / `conversation.version.restored`。
跨租户一律 404；只读角色不能存版/恢复（403）。

版本号在会话内**严格 +1**（取当前最大值 +1），删除旧版也不复用旧号。

### 3.5 前端

会话头部「历史」按钮打开抽屉（`frontend/src/features/chat/history/ConversationHistory.tsx`，
样式 `frontend/src/features/chat/history/conversation-history.css`）：
列表显示版本号、来源、备注、时间与消息数；可手动存版、按版本恢复。
恢复成功后直接切到新会话，抽屉关闭。

## 4. 边界

- **不覆写原消息表**：恢复永远产生新会话，原会话保留（连 `summary` 都不动）。
- **版本属于单个会话**：没有跨会话版本，也不做版本之间的 diff。
- **摘要状态随版本存**：摘要覆盖范围变了，旧版本的摘要状态保持不变——
  快照是「那一刻」的真相，不是「现在」的投影。
- **自动存版随保留策略清理**：旧的自动版本会被删；需要长期留存的用「手动存版」，
  但手动版同样受保留份数限制（见 §3.1）。
- **租户隔离**：`conversation_versions` 继承 `TenantScoped`，
  跨租户读一律 404（不泄露「该 id 是否存在」）。
- **存储位置不变**：快照进数据库，不进外部服务；备份口径本轮不改
  （`export_tenant` 是否包含版本由备份格式决定）。

## 5. 明确不做

- **不做就地回滚**（不删消息、不改消息、不清空重写）：恢复只产出新会话。
- **不做增量 / 差异存储**：全量快照，简单可验证。
- **不做跨会话版本、不做版本树 / 分支合并**：版本号在会话内严格递增。
- **不做「自动存版 + 手动存版」之外的第三种来源语义**：`source` 只有
  `auto` / `manual` / `fork` 三种。

## 6. 实现位置

| 关注点 | 位置 |
|---|---|
| 快照 / 复制服务 | `backend/app/services/conversations/conversation_history.py` |
| 分叉（共用复制路径） | `backend/app/services/conversations/conversation_fork.py` |
| 接口 | `backend/app/api/v1/conversations/conversation_version.py` |
| DTO | `backend/app/schemas/conversation_version_dto.py` |
| 表定义 | `backend/app/models/entities.py`（`ConversationVersion`） |
| 自动存版挂接 | `backend/app/services/agents/runtime/agent_runtime.py`（一轮对话 commit 之后） |
| 配置 | `CONVERSATION_VERSION_RETENTION`（默认 20） |
| 前端 | `frontend/src/features/chat/history/ConversationHistory.tsx` + `conversation-history.css` |

## 7. 测试

`backend/tests/conversations/test_conversation_versions.py`（8 条）：

- 手动存版 → 列表/详情拿得到快照；版本号从 1 单调递增；
- 一轮对话后自动产生一版（`source=auto`，2 条消息）；
- 恢复 v1 → 新会话消息数/顺序与快照一致，**原会话消息数不变**；
- 分叉复制后 `role` / `content` / `created_at` 与源消息逐字段一致
  （抽公共函数后行为不变）；
- viewer 恢复 403；跨租户列表 404；不存在的版本 404。

`backend/tests/conversations/test_fork.py`（14 条）守着分叉的原有行为。

前端 `frontend/src/features/chat/history/ConversationHistory.test.tsx`（1 条）：
抽屉列出服务端返回的版本、来源与备注。
