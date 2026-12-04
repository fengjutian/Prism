# 资源级授权（ABAC）

> 状态：已实现。对标 Octop 时列为「ABAC 未做」的那一项。
> 相关代码：`services/governance/abac.py`、`api/v1/governance/abac.py`、`models/entities.py` 的 `AbacRule`。

## 1. 问题

原来的授权只有三角色 RBAC：`viewer` / `developer` / `admin`。它回答的是
「这个角色能不能建 Agent」，回答不了「这个 developer 能不能改**别人**的 Agent」。
同租户里所有 developer 对彼此的资源完全可见可改，这在一个组织共用一套
Agent 平台时是不可接受的。

## 2. 根因

RBAC 的授权粒度是**动作类型**，不是**资源实例**。角色矩阵里没有「这个资源属于谁」
这一维，也没有「这个资源打了什么标签」这一维。要补上这两维，需要：

1. 资源侧有可判定的属性（归属人、标签）；
2. 一条把「主体属性 + 资源属性 + 动作」映射成允许/拒绝的策略；
3. 在数据访问前强制执行，而不是只在前端隐藏按钮。

## 3. 方案

### 3.1 资源属性

`agents` 与 `knowledge_bases` 各增加两列：

| 列 | 含义 |
|---|---|
| `owner_id` | 创建者。取 `principal.user_id`（API Key 也会绑定到一个人），没有登录人时退化为 `key_id` |
| `labels` | 任意字符串键值，例如 `{"env": "prod", "team": "finance"}` |

`owner_id` 在创建时写入，之后**不能通过更新接口改**；`labels` 可随
`PATCH /agents/{id}`、`PATCH /knowledge-bases/{id}` 更新。

### 3.2 规则模型

一条规则是「主体过滤 + 资源属性等值匹配 + 效果」：

```json
{
  "name": "developer-own-agents",
  "effect": "allow",
  "resource_type": "agent",
  "action": "read",
  "subject_roles": ["developer"],
  "match": {"owner_id": "$subject.user_id"}
}
```

- `resource_type`：`agent` / `knowledge_base` / `*`
- `action`：`read` / `write` / `*`
- `subject_roles`、`subject_user_ids` 为空表示不限制主体
- `match` 的键支持 `id` / `name` / `owner_id` / `labels.<key>`；值可以是字面量，
  也可以是 `$subject.user_id` / `$subject.key_id` / `$subject.role`
- `effect`：`allow` / `deny`，**deny 优先于 allow**
- `priority`：数字小的先评估，只影响同效果内的顺序与排障展示

### 3.3 生效范围：按资源类型显式开启

- 某租户为 `agent` 建了第一条启用规则 → `agent` 进入 ABAC 管辖，**默认拒绝**，
  必须命中 allow 规则才放行；
- 没有规则 → 完全沿用 RBAC，不隐式收紧。

这样升级不会让存量部署突然 403，也让「规则」和「没有规则」的语义可区分。
注意粒度是 `(resource_type, action)`：只给 `read` 配了规则时，`write` 仍走 RBAC。

### 3.4 接入点

| 资源 | 读 | 写 |
|---|---|---|
| Agent | 详情、列表、会话读取、**版本历史 / 发布历史** | 更新、删除、建会话、发消息、存版本、回滚、发布 / 调灰度 / 撤回 |
| 知识库 | 详情、列表、文档读取、检索 | 更新、删除、上传/删除文档、重建索引 |

版本与发布历史含完整 prompt 快照，必须跟 Agent 本身过同一道门，
否则「读不到 Agent 却能读它的历史版本」就是一个现成的绕过。

列表接口在存在规则时**先取全量、逐行判定、再分页**——规则可以匹配任意属性，
SQL 里无法安全下推。Agent/知识库的量级下这个代价可接受；真到需要分页下推时，
再为高频属性建索引列是下一步。

### 3.5 管理接口

| 方法 | 路径 | 权限 |
|---|---|---|
| GET | `/api/v1/abac/rules` | `read` |
| POST | `/api/v1/abac/rules` | `write:policy` |
| PATCH | `/api/v1/abac/rules/{id}` | `write:policy` |
| DELETE | `/api/v1/abac/rules/{id}` | `write:policy` |
| POST | `/api/v1/abac/check` | `read` |

`/abac/check` 不写审计、不改状态，用来回答「当前身份对某个资源为什么能/不能访问」。

被拒绝的请求会写一条 `abac.deny` 审计（含规则名、动作、资源 id），
但**不记录资源内容**。

### 3.6 admin 绕过

`ABAC_ADMIN_BYPASS=true`（默认）让 `admin` 不受资源规则约束，只有
`developer` / `viewer` 被规则限制。理由很实际：权限系统最危险的失败模式是
管理员把自己锁在外面，之后再也没人能改规则。需要连管理员一起按资源隔离时
把它设为 false，此时只有平台超管（`platform_admin`）能兜底。

## 4. 边界（明确不做）

- **不做表达式语言**。只有等值匹配与主体引用；一旦允许函数调用，规则本身
  就成了执行面。
- **不做 `not` / 范围 / 正则**。需要「除了 owner 都不行」时，用默认拒绝即可
  （有规则时本来默认就是拒绝），不需要取反。
- **不做资源继承 / 层级**。Agent 与知识库是平铺的，没有「文件夹」概念。
- **不做按人过滤的审计查询**。审计仍是租户级、按动作/资源前缀查。
- **不做前端规则编辑器**。本批只提供 API 与 `check` 接口；界面可以后补，
  规则是低频运维操作。
- **不覆盖全部资源类型**。目前只接 Agent 与知识库；工具、工作流、团队仍是
  RBAC + 各自的授权逻辑。

## 5. 验证

`backend/tests/governance/test_abac.py` 覆盖：

- 无规则时行为与 RBAC 一致；
- owner-only 规则：归属人可读、其他 developer 403、列表过滤；
- deny 覆盖 allow；
- 跨租户规则不串；
- admin 绕过；
- 知识库归属隔离；
- 规则的增删改与权限（developer 不能写规则）。
