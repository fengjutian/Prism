# 会话历史版本化

> 对标：Octop `infra/history` 的线程版本化历史（见
> [octop-feature-inventory.md](octop-feature-inventory.md) §1 的 🟡 行）。
> 状态：**已实现**（自动存版 + 手动存版 + 查看 + 按快照恢复；默认保留最近 20 版）。
> 设计稿：[gap-closing-plan.md](gap-closing-plan.md) §1.2。

## 1. 问题

消息表只有「当前状态」：`messages` 没有 version、没有软删除，`conversations`
也只有摘要。于是「这个会话在第 3 轮时长什么样」无处可查——
用户想回到某个节点只能靠分叉，而分叉只能从**现在**的某条消息切。

## 2. 方案

### 2.1 存什么

`conversation_versions` 一版一行，存**全量 JSON 快照**：

```json
{"messages": [{"role": "user", "content": "…", "created_at": "…"}]}
```

`summary` / `summary_message_count` 与快照**同版本存**：
只存消息不存摘要覆盖范围，恢复出来的会话会出现「摘要覆盖了不存在的消息」。

不做增量链：回溯要重放，复杂度换不来收益。空间靠**限量**：
`CONVERSATION_VERSION_RETENTION`（默认 20，`<=0` 关闭版本化）只保留最近 N 版。

### 2.2 什么时候存

- **自动**：每轮对话落库后由运行时存一版（`source=auto`，带 `run_id`）。
  快照失败只记日志，**不影响已经成功的运行**。
- **手动**：`POST /conversations/{id}/versions`，可带一句备注（`source=manual`）。

### 2.3 恢复 = 新建会话

恢复**不覆写原消息表**：覆写会破坏「历史即真相」与审计链，也让误点无法挽回。
实现是拿快照复制出一个新会话（标题带 `(恢复 vN)`），原会话一个字段都不改。

## 3. 接口

| 端点 | 权限 | 说明 |
|---|---|---|
| `GET /api/v1/conversations/{id}/versions` | `read` | 版本列表（新→旧，**不含快照正文**） |
| `GET /api/v1/conversations/{id}/versions/{version}` | `read` | 单版详情（含快照与摘要状态） |
| `POST /api/v1/conversations/{id}/versions` | `write:agents` | 手动存版，body `{label?}` |
| `POST /api/v1/conversations/{id}/versions/{version}/restore` | `write:agents` | 按快照新建会话，返回完整会话对象 |

审计：`conversation.version.created` / `conversation.version.restored`。
跨租户一律 404；只读角色不能存版/恢复（403）。

## 4. 前端

会话头部「历史」按钮打开抽屉（`frontend/src/features/chat/ConversationHistory.tsx`）：
列表显示版本号、来源、备注、时间与消息数；可手动存版、按版本恢复。
恢复成功后直接切到新会话，抽屉关闭。

## 5. 边界

- **不做增量/差异存储**：全量快照，简单可验证。
- **不做就地回滚**：恢复永远产生新会话，原会话保留。
- **不做跨会话版本**：版本属于单个会话。
- **不把快照写进备份之外的地方**：`export_tenant` 是否包含版本由备份口径决定，
  本轮不改备份格式。
- **自动存版随保留策略清理**：旧的自动版本会被删；需要长期留存的用「手动存版」，
  但手动版同样受保留份数限制（见 §2.1）。

## 6. 实现位置

| 关注点 | 位置 |
|---|---|
| 快照 / 恢复服务 | `backend/app/services/conversation_history.py` |
| 接口 | `backend/app/api/conversation_version_routes.py` |
| DTO | `backend/app/schemas/conversation_version_dto.py` |
| 自动存版挂接 | `backend/app/services/agent_runtime.py`（一轮对话 commit 之后） |
| 配置 | `CONVERSATION_VERSION_RETENTION`（默认 20） |
| 前端 | `frontend/src/features/chat/ConversationHistory.tsx` + `conversation-history.css` |

## 7. 测试

`backend/tests/test_conversation_versions.py`（7 条）：

- 手动存版 → 列表/详情拿得到快照；版本号从 1 单调递增；
- 一轮对话后自动产生一版（`source=auto`，2 条消息）；
- 恢复 v1 → 新会话消息数/顺序与快照一致，**原会话消息数不变**；
- viewer 恢复 403；跨租户列表 404；不存在的版本 404。

前端 `frontend/src/features/chat/ConversationHistory.test.tsx`（1 条）：
抽屉列出服务端返回的版本、来源与备注。
