# Agent 版本与回滚

> 对标：Octop 的 Agent 发布与版本（`AgentVersion` 模型，见 octop-feature-inventory §「Agent 发布与版本」）
> 状态：**已实现（配置快照与回滚；发布 / 灰度见
> [agent-releases.md](agent-releases.md)）**

配套：[会话模式](../conversations/conversation-modes.md)、[技能系统](../../api-contract.md)。

## 1. 问题：Agent 的配置是「原地改」的

现在改一个 Agent 的配置，就是直接 `PATCH /agents/{id}` 覆盖掉：

| 字段 | 改坏了会怎样 |
|---|---|
| `system_prompt` | 模型开始胡说，或者不再按要求输出格式 |
| `model` | 换了个模型，行为整个变了（还可能贵几倍） |
| `skill_names` | 挂了个不对的技能，指令互相打架 |
| `name` / `description` | 影响列表里的辨识 |

改坏了之后：

- **回不去**。旧配置没留任何地方。
- **说不清**。审计链能证明"改过"，但没人记得改之前是什么样、什么时候改的、
  改的是哪一项。

更麻烦的是前端：**根本没有编辑 Agent 的界面**。创建 Agent 走的是
`prompt()` 问个名字，其余字段全是硬编码的默认值。改 prompt 得发 API 请求。

也就是说，这个能力缺的不是"一个回滚按钮"，而是**一整条配置管理链路**。

## 2. 根因：配置没有「状态」的概念

现在的模型里，一个 Agent 只有**一份**配置：改就是覆盖，没有历史。

要做版本与回滚，得先把「一次配置」显式化成**一个可存储、可比较、可回放的对象**。

同时得回答一个容易被跳过的问题：**一次「版本」到底包含什么？**

### 2.1 快照的边界：只装 restore 会改的字段

这是整个设计里最容易做错的地方。

Agent 的"配置"看起来包含两摊东西：

1. **Agent 自身字段**：`name` / `description` / `system_prompt` / `model` / `skill_names`；
2. **工具授权**：靠 `policy_rules` 里 `agent_id` 非空的那些行表达。

如果快照把两摊都装进去，回滚就会去改策略规则——那意味着删掉快照之后
别人新建的授权、改掉的优先级。那是**别人的改动**，而且策略规则有自己的
`priority`、`note`、`effect` 等元信息，用快照覆盖会把它抹平。

所以定一条硬规则：

> **快照里有的字段，restore 就会改；快照里没有的字段，restore 一概不动。**

于是快照只装 Agent 自身那五个字段。工具授权的版本化是**另一件事**
（策略规则本身的历史与差异），不在这个功能范围内——文档「明确不做」里写清。

这条规则的收益是：回滚**永远不会碰到**快照之外的东西，行为完全可预测。

### 2.2 什么时候产生版本

选「**每次保存之后**」存一版，而不是「改之前」：

- 改之前存 → 版本列表里没有当前状态，回滚目标永远是"上一个"，
  用户看不到"现在的样子是哪一版"；
- 改之后存 → 版本列表是一条**完整的状态序列**，最后一版就是当前状态，
  编号连续，回滚目标就是"第 N 版"。

（回滚之后这个等式会失效，靠 `is_current` 标记补上——见 §2.3。）

具体：

- **创建 Agent** → 自动存 v1（这样 v1 就是初始状态）；
- **更新 Agent** → 改完之后自动存一版；
- **手动存档** → `POST /agents/{id}/versions`，可带标签（"上线前""实验版"）。

自动版本记 `changed`（这次相对上一版改了哪些字段），让版本列表读起来
像一份变更日志，而不是一串时间戳。

### 2.3 回滚不产生新版本

回滚是**回到一个已有的点**，不是产生一个新的点。

如果回滚也存一版，版本序列会出现"v5 的内容 = v3 的内容"这种重复，
用户会困惑"到底哪个是现在的"。所以回滚只改 Agent，**不写版本**，
但**写审计**（`agent.version.restored`）——审计记的是"发生了什么"，
版本记的是"有哪些状态"，两者分工不同。

**代价**：回滚之后，「最后一版 = 当前状态」这个等式不再成立——
最后一版（v2）描述的是改坏之前那个状态，而 Agent 现在是 v1 的样子。

所以版本列表里带一个 **`is_current`** 标记：它比的是 Agent 当前配置与该版
快照。回滚之后标记落在 v1 上，用户一眼能看出哪一版在生效。

没有这个标记的话，用户只能靠猜——而"猜当前生效的是哪一版"恰恰是看版本历史
最想解决的问题。

### 2.4 版本号与保留

- 版本号在**单个 Agent 内**单调递增（1, 2, 3...），不回填、不复用；
- 自动版本最多留 **50** 条，超了删最旧的自动版本；
- 手动版本最多留 **100** 条，超了删最旧的手动版本。

为什么要有上限：版本表会随 Agent 数量线性增长，而 `system_prompt` 可能有
两万字。不封顶迟早出问题。50 次自动版本对应 50 次配置修改，对一个 Agent
来说绰绰有余。

手动版本上限更高：手动存档是**有意识留的**，删掉要谨慎。

删最旧而不是删最新，是因为最新的永远是当前状态。

## 3. 方案

### 3.1 数据模型

新表 `agent_versions`：

| 列 | 说明 |
|---|---|
| `id` | 主键 |
| `agent_id` | 外键 → `agents.id`，**级联删除**（Agent 没了，历史也没意义） |
| `version` | Agent 内递增的版本号 |
| `label` | 人给的标签（手动存档用），可空 |
| `source` | `auto` / `manual` |
| `snapshot` | JSON：name / description / system_prompt / model / skill_names |
| `changed` | JSON 数组：相对上一版改了哪些字段 |
| `created_by` | 谁存的 |
| `created_at` | 什么时候存的 |

`(agent_id, version)` 唯一。

**级联删除**：与 `Conversation` 一致（`Agent.conversations` 也是
`cascade="all, delete-orphan"`）。审计记录不级联是另一回事——审计要"发生了什么"
可追溯，版本历史是 Agent 自己的从属数据。

### 3.2 服务

`services/agents/catalog/agent_versions.py`：

- `snapshot_of(agent) -> dict`：取当前配置；
- `create_version(db, agent, *, label, source, actor) -> AgentVersion`：
  算 `changed`、写版本、清理超限的旧版本；
- `list_versions(db, agent_id)`：按版本号降序；
- `get_version(db, agent_id, version_id)`：取详情（含 snapshot）；
- `restore_version(db, agent, version, actor) -> Agent`：
  按快照覆盖 Agent 自身字段，**返回改了哪些字段**。

**回滚前必须校验技能还在**：`skill_names` 存的是名字，不是 id
（见 `Agent.skill_names` 的注释）。技能被改名或删除后，回滚会挂上不存在的
技能——运行时是「跳过而不是报错」（见 `compose_system_prompt`），那意味着
**回滚看起来成功了，实际少了一组指令**。所以回滚前调
`assert_skills_exist`，缺了就 422，明说缺哪个。

这是"回滚必须诚实"的一部分：不能悄悄回滚成一个残缺的状态。

### 3.3 接口

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/agents/{id}/versions` | read | 版本列表（**不含** snapshot 全文，只含元信息、`changed` 与 `is_current`） |
| GET | `/agents/{id}/versions/{vid}` | read | 版本详情（含 snapshot） |
| POST | `/agents/{id}/versions` | write:agents | 手动存一版，`label` 可选 |
| POST | `/agents/{id}/versions/{vid}/restore` | write:agents | 回滚 |

列表不带 snapshot 全文：50 个版本 × 2 万字的 prompt 是个不小的响应，
而列表里用不上正文——要看正文就去点详情。

回滚的响应**报告改了什么**：

```json
{
  "agent": { ... },
  "restored_version": 3,
  "changed_fields": ["system_prompt", "model"]
}
```

不说清楚改了哪些字段，用户只能自己去对比前后两个 Agent。

### 3.4 前端：Agent 管理面板

新增「Agent」视图（侧栏第二项）：

- 左边：Agent 选择器 + 版本历史列表（版本号、来源、标签、改了哪些字段、时间）；
  当前生效的那一版标「当前」，并**不显示**它的「恢复」按钮（恢复它没有意义）；
- 右边：编辑表单（名称 / 描述 / 模型 / 系统提示词 / 技能）+ 保存。

技能按**名称**填写，多个用逗号分隔——名称必须已存在，否则保存被服务端拒绝
（422，并把缺的名字报出来）。前端没有技能选择器：技能管理本身还没有界面。

保存之后版本列表自动多一条——这就是「每次修改都留下历史」的可见形式。

回滚要**先确认**（`confirm`），因为它会覆盖当前配置。回滚成功后表单与版本列表
一起刷新，侧栏里的 Agent 名称/模型也跟着更新。

## 4. 边界

| 边界 | 处理 |
|---|---|
| 回滚到含已删除技能的版本 | 422，明说缺哪个技能，不回滚成残缺状态 |
| 回滚不存在的版本 | 404 |
| 版本列表超过上限 | 删最旧的同源版本；手动版本优先保留 |
| Agent 被删除 | 版本随之删除（级联） |
| 跨租户访问版本 | 404（跨租户 id 一律不可见） |
| 同一 Agent 并发保存 | 版本号可能跳号；不追求严格连续 |
| 快照里的 `description` 为 null | 正常，清空描述就是 null |

## 5. 明确不做

- **不做工具授权的版本化**。快照只装 restore 会改的字段；策略规则的历史
  是另一件事（见 §2.1）。
- **不做版本的 diff 视图**。只给"这一版是什么"和"回到这一版"。
- **不做跨 Agent 的版本比较**。
- **不做发布/灰度**。那是 roadmap 里另一件事：版本 ≠ 发布。
- **不做定时任务、会话、知识库引用的版本化**。范围只到 Agent 自身配置。
- **不做回滚产生新版本**（见 §2.3）。
- **不做版本删除接口**。超限自动清理，不给手工删——手工删会让"版本号"
  和"实际存在的版本"对不上。
- **不做乐观锁**。并发保存可能丢一次改动；版本历史能让人事后看出来，
  但不做冲突检测。

## 6. 实现位置

| 关注点 | 位置 |
|---|---|
| 迁移 | `backend/alembic/versions/c4e7a1b93d20_add_agent_versions.py` |
| 模型 | `backend/app/models/entities.py`（`AgentVersion`） |
| 服务 | `backend/app/services/agents/catalog/agent_versions.py` |
| 接口 | `backend/app/api/v1/agents/agent_version.py` |
| 自动存版的挂载点 | `backend/app/api/v1/agents/crud.py`（`create_agent` / `update_agent`） |
| DTO | `backend/app/schemas/dto.py`（`AgentVersionSummary` / `AgentVersionRead` / `AgentRestoreResult`） |
| 前端 | `frontend/src/features/agents/AgentEditor.tsx`（版本历史抽屉）、`frontend/src/api.ts`、`frontend/src/types.ts` |

## 7. 测试

- 自动版本：创建 Agent 产生 v1；每次更新产生新版本且版本号递增；
- **没真改就不存版**：重复保存同样的内容，版本数不变；
- `changed` 正确：只改了 prompt 就只列 `system_prompt`；
- 手动存档：可带标签，source 是 `manual`；
- 列表按版本号降序，**不含** snapshot 全文；
- 详情含 snapshot；
- `is_current`：改完之后是最后一版；**回滚之后标记落到被恢复的那一版**；
  通过别的途径改的（对不上任何一版）时**不标任何一版**；
- 回滚：Agent 字段回到那一版；响应报告改了哪些字段；
- **回滚不产生新版本**（版本数不变）；回滚写审计；
- **回滚不动工具授权**（策略规则还在）；
- 回滚到含**已删除**技能的版本 → 422，且 Agent **未被改动**；
- 回滚到含**已停用**技能的版本 → 成功（停用是管理员的选择，不是技能没了）；
- 版本上限：超过 50 条自动版本时删最旧的；手动版本不被自动清理；
- 跨租户 404；按 id 取别人的版本 404；
- 权限：viewer 能看不能存/回滚；
- 删除 Agent 时版本随之删除。

### 负例验证

把「不自动存版」「没改也存版」「回滚不覆盖字段」「回滚不校验技能」
「回滚也存新版本」「回滚动了工具授权」「不清理超限版本」「列表带上 snapshot」
「`is_current` 恒为 true」逐个改坏一次，确认对应用例真的会红。
