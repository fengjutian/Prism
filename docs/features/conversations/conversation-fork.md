# 会话分叉（fork）

> 状态：**已实现**
> 对标：Octop `infra/agents/threads/fork.py`

## 1. 要解决什么

同一段对话想试两条不同走法：换个说法、换个模型、换个模式。
如果没有分叉，只能在同一个会话里继续问——原会话被污染，回不到干净的分支点。

## 2. 语义

`POST /conversations/{id}/fork`，body `{ up_to_message_id?, title? }`：

- 不传 `up_to_message_id` → **整段分叉**（复制全部消息，继承摘要）；
- 传入 → 复制到该消息**为止（含）**，之后的丢弃；
- 新会话沿用原会话的 Agent 与模式（Ask/Plan/Craft）；
- 标题默认 `"{原标题} (分支)"`，可覆盖；
- 原会话**完全不受影响**。

## 3. 两个刻意的取舍

**① 切点按顺序位置确定，不按时间比较。**
Mock provider 下两条消息可能落在同一微秒，用 `created_at <= target` 会多带一条。
这里先按 `(created_at, id)` 取出全部、定位下标、再切片——结果确定。

**② 部分分叉丢弃摘要。**
摘要覆盖的是"前 N 条消息"。如果切点落在覆盖范围中间，沿用旧摘要会让新分支
凭空多出它并没有的对话。所以只有**整段分叉**才复制 `summary` 与
`summary_message_count`；部分分叉把两者清零，让新分支自己重新积累。

## 4. 接口

```bash
# 整段分叉
curl -X POST -H "Authorization: Bearer $API_KEY" \
  -H 'Content-Type: application/json' -d '{}' \
  localhost:8000/api/v1/conversations/<id>/fork
# => {"conversation": {...}, "messages": 6}

# 从某条消息处切
curl -X POST ... -d '{"up_to_message_id": "<message_id>", "title": "另一条路"}' ...
```

前端：会话头部有「分叉」按钮（整段分叉），分叉后自动切到新会话并提示复制了多少条。

## 5. 边界

- 单次最多复制 `MAX_FORK_MESSAGES`（5000）条消息，超过返回 422；
- 指定的消息必须属于该会话，否则 404（防止拿别的会话的 id 猜数据）；
- 需要 `write:agents`；受租户隔离约束；
- 审计记录 `conversation.fork`（含源会话 id 与消息数）；
- **不复制**运行记录、工具调用、审计（它们属于原会话的历史，复制没有意义）。

## 6. 实现位置

| 关注点 | 位置 |
|---|---|
| 分叉逻辑 | `backend/app/services/conversations/conversation_fork.py` |
| 接口 | `backend/app/api/v1/conversations/fork.py`（`POST /conversations/{id}/fork`） |
| 前端 | `frontend/src/App.tsx` 会话头部「分叉」按钮 |

## 7. 测试

- 整段分叉：消息数与内容一致、id 全为新、Agent 一致、标题带 "(分支)"；
- 模式被继承；自定义标题生效；空会话分叉得到空会话；
- 按消息切分：首条 / 中间一条，复制数量与内容正确；
- 摘要：整段分叉保留、部分分叉清零；
- 用**别的会话的消息 id** 分叉 → 404；未知会话 → 404；
- viewer 403；跨租户 404；审计留痕；**原会话不被修改**。
