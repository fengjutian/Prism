# Agent 发布与灰度

> 对标对象：Octop「Agent 发布 / 灰度 / 回滚到发布点」（V1.0 Platform，提前到 V0.4 做）
> 状态：**已实现**（stable / canary 两通道、按会话粘性分流、转正、撤回、发布快照；
> 界面：版本历史里可发布、发布区可拉灰度滑杆与转正/撤回）
> 目标版本：V0.4

## 1. 问题

`AgentVersion` 解决了「配置改过哪些点、能回到哪一版」，但**没有解决「线上现在跑哪一版」**：

- 改完 Agent 立刻全量生效，没法先给 5% 的流量试；
- 所谓「回滚」是改 Agent 表，等于把历史配置又写一遍——回滚本身也变成一次线上变更；
- 线上跑的是哪一版，只能靠「Agent 当前值 == 某个版本快照」去猜。

版本是**存档**，发布是**承诺**。两者不是一回事。

## 2. 根因

之前的模型把「配置」和「生效」当成同一个东西：`agents` 表既是配置源，也是运行时输入。
一旦这两者绑定，就没有地方表达「这条配置还没有批准上线」。

要拆出来，需要三个东西：

1. 一个不可变的**发布记录**（快照 + 通道 + 流量）；
2. 一个确定的**分流规则**（谁能命中灰度）；
3. 一个明确的**转正/撤回**动作（不是「再改一次配置」）。

## 3. 方案

### 3.1 两条通道，不做任意权重表

| 通道 | 含义 | 约束 |
|---|---|---|
| `stable` | 全量（隐式 100% - canary%） | 每个 Agent 至多一条 active |
| `canary` | 按 `traffic_percent` 抽流量 | 每个 Agent 至多一条 active |

任意权重表会让「稳定版是谁」变成需要计算的问题；两条通道让回滚永远是
「把 stable 指回上一版」这一个动作。

- 首次发布必须是 `stable`（没有稳定版时，canary 的剩余流量无处可去）；
- canary 上限 99%：100% 就是全量，那应该走 `promote`；
- 发新的 stable 会归档旧 stable **和**旧 canary；发新的 canary 会归档旧 canary。

### 3.2 分流必须粘

`agent_releases.bucket_of` 对 `conversation_id` 做 SHA-256 取前 4 字节 mod 100：

```text
bucket(conversation_id) < canary.traffic_percent  → canary
否则                                                → stable
```

同一个会话永远落在同一条发布上。否则同一段对话里模型会突然换人，
上下文、工具行为、语气全部错乱——那不是灰度，是随机故障。

没有 conversation（无状态调用）时用固定桶，结果同样确定。

### 3.3 快照自带，不引用版本行

`agent_releases.snapshot` 是发布时刻的**配置副本**（name / description /
system_prompt / model / skill_names）。

- 版本行会被自动清理（`MAX_AUTO_VERSIONS = 50`），线上行为不能因为一次清理就变；
- 之后改 Agent 表，不影响已发布的流量；
- 回滚 = 发布上一版的快照，而不是把旧值写回 Agent 表。

**Secret 授权不在快照里**（`secret_names` 永远取 Agent 当前值）：
和工具授权同一个道理——回滚不该把凭据权限带回旧状态。少授权是故障，多授权是越权。

### 3.4 运行时怎么用它

`AgentRuntime._respond`（`backend/app/services/agents/runtime/agent_runtime.py`）：

```python
release = agent_releases.resolve_release(db, agent.id, conversation.id)
effective = agent_releases.effective_agent(agent, release)   # 快照 + 当前 secret 授权
```

`effective` 是 `EffectiveAgent` 数据类，**不是 ORM 对象**：
把快照写回 `agents` 表会把一次灰度变成对线上配置的永久修改。

`runs.release_id` 记录这次运行实际用了哪条发布；`run.started` 事件里也带
`release_id`，排查「这条回答是哪一版产生的」不需要做时间推理。

审批续跑（`_resume_state`）沿用 `run.release_id`，**不重新分流**：
一次审批后的运行换到另一版，检查点里的上下文就对不上了。

### 3.5 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/agents/{id}/releases?include_archived=` | 发布列表 |
| POST | `/agents/{id}/releases` | 发布某一版到 stable / canary |
| PATCH | `/agents/{id}/releases/{rid}` | 调整灰度比例（0..99） |
| POST | `/agents/{id}/releases/{rid}/promote` | 灰度转正 |
| DELETE | `/agents/{id}/releases/{rid}` | 撤回灰度（归档 canary） |

全部写 `write:agents` 权限，每次变更都落审计
（`agent.release.published` / `.traffic_changed` / `.promoted` / `.archived`）。

## 4. 边界（不做什么）

- **不做按用户/租户/地域分灰度**。当前只有「按会话哈希」一种分流；
  按人分流需要身份维度的稳定标识，属于下一层能力。
- **不做多版本同时在线**。同一时刻最多一个 stable + 一个 canary。
- **不做定时发布 / 自动回滚**。回滚是人的决定；自动回滚需要可靠的健康指标，
  而「回答不好」没有客观指标。
- **不做发布审批流**。发布本身就是一个显式动作 + 审计，不再套一层审批。
- **不改工具授权**。`policy_rules` 不随发布走，原因见 agent-versions.md §2.1。

## 5. 验证

`backend/tests/agents/test_agent_releases.py`（11 条）：

- 首发必须是 stable、canary 需要先有 stable、100% 被拒、未知版本 404；
- **发布后改 Agent 不影响线上**（这一条是整个功能的立身之本）；
- 转正后全量走新版本、旧 stable 被归档；
- 50% 灰度下，同一会话两次请求命中同一条发布；不同桶的会话分别命中 canary / stable；
- 撤回灰度后流量回到 stable；stable 不能直接下线；
- viewer 不能发布；跨租户发布列表 404。

## 6. 界面

版本历史弹窗（`frontend/src/features/agents/AgentEditor.tsx`）里：

- 每条版本有「发布」（→ stable）与「灰度」（→ canary 0%）；
- 顶部「发布」卡片列出生效中的发布：稳定版显示「全量」，灰度显示 0..99 的滑杆，
  松开即调流量；灰度还有「转正」「撤回」两个动作；
- 没有稳定版时「灰度」按钮禁用（与后端 409 的规则一致，避免让用户点出错误）。

## 7. 后续

- 按用户维度灰度（需要 Principal 维度的稳定标识）；
- 发布健康度看板（错误率 / 平均耗时按发布对比）——现在只能靠 `runs.release_id` 手查。
