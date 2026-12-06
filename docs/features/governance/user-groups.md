# 用户组与按组资源共享

> 状态：已实现（V1.2 P1）。对标 Octop 时列为「用户组与资源共享」的那一项。
> 相关代码：`models/entities.py` 的 `UserGroup` / `UserGroupMember` / `ResourceGrant`、
> `services/identity/user_groups.py`、`api/v1/identity/user_groups.py`、
> 判定接入点在 `services/governance/abac.py`。
> 前端：`features/organization/UserGroupsPanel.tsx`（组织 → 用户组）、
> `features/agents/AgentShareModal.tsx`（Agent 列表 → 共享）。

## 1. 问题

原来的资源级授权（[abac.md](abac.md)）只能按 `owner_id` 做等值匹配，能表达
「只有我」，表达不了「我和我的组」。

把组里的每个人逐条写进规则也能凑出同样效果，但那会把授权表变成
「资源数 × 人数」：招一个人要改所有相关资源，走一个人要逐条回收，
而且很难回答「这个 Agent 到底共享给了哪些人」。组把**授权**和
**成员变化**解耦：资源只引用组，成员的进出只改一处。

## 2. 数据模型

| 表 | 关键列 | 说明 |
|---|---|---|
| `user_groups` | `tenant_id` + `name` 唯一 | 组是租户级命名容器，跨租户同名互不影响 |
| `user_group_members` | `group_id` + `user_id` 唯一 | `user_id` 指向 `users.id`（**人**），不是 API Key |
| `resource_grants` | `tenant_id` + `resource_type` + `resource_id` + `group_id` 唯一 | 一条共享授权，`permission` 只有 `read` / `use` |

为什么成员按**人**存：同一个人可能同时有登录会话、CLI 密钥、CI 密钥。
按密钥存会把「一个人」切成几份，移出组时只回收了其中一把。
这与偏好、ABAC 的主体口径一致（见 `services/identity/users.py`）。

为什么 `permission` 只有两档：

- `read`：能在列表里看到、能读配置；
- `use`：在 `read` 之上，能开新会话、发消息、整理自己的会话；
- **没有 `write`**：改 Agent 配置仍然只属于真正有写权限的人。
  「共享给别人用」不该等于「把提示词编辑权交出去」。

## 3. 判定顺序

共享是**加法**：它只可能把「拒绝」变成「放行」，永远不扩大拒绝范围。
在 `abac.decide()` 里的顺序是：

```
敏感级别上限 → 显式 deny 规则 → 显式 allow 规则 → 组共享 → 默认拒绝
```

几个要点：

- **级别上限最先**：共享 L3 的 Agent 给一个上限 L2 的成员，他仍然看不到。
  数据级别的语义是「这个人能看多高的密级」，不能被一次共享绕过。
- **deny 在共享之前**：管理员写下「禁止所有人」时，一次共享不该把它抵消。
- **共享不影响 RBAC**：`viewer` 进组不会因此获得 `write:agents`。
  组只回答「这一个资源能不能访问」。
- **没有规则时共享无意义也无害**：该资源类型还没配 ABAC 规则时，
  RBAC 本来就放行，共享不会改变任何结果。

列表接口（`GET /agents`）走 `abac.visible()`，组关系只查一次库后复用，
避免逐行判定变成 N+1。

## 4. 接口

| 方法 | 路径 | 权限 |
|---|---|---|
| GET | `/api/v1/user-groups` | `read` |
| POST | `/api/v1/user-groups` | `write:members` |
| GET | `/api/v1/user-groups/{id}` | `read` |
| PATCH | `/api/v1/user-groups/{id}` | `write:members` |
| DELETE | `/api/v1/user-groups/{id}` | `write:members` |
| PUT | `/api/v1/user-groups/{id}/members` | `write:members` |
| GET | `/api/v1/agents/{id}/access` | Agent 的 `read` |
| PUT | `/api/v1/agents/{id}/access` | Agent 的 `write` |

PUT 都是**全量替换**：客户端提交完整清单，服务端先删后建。
这样「回收」不需要额外的删除接口，也不会出现「少传一条就被静默保留」。

共享范围由「能改这个 Agent 的人」决定：`PUT /agents/{id}/access` 走
`abac.enforce(action="write")`，不额外要求 `write:agents` 权限点——
资源级写权限已经覆盖了它，再叠一层只会让自定义角色下的共享不可用。

`PUT /user-groups/{id}/members` 只接受**本租户内真实存在**的人：
写进一个不存在的 `user_id` 不会报错，只会让授权永远不生效，
「配了却不生效」是最难排查的一类故障。

## 5. 生命周期

| 事件 | 结果 |
|---|---|
| 移出组 | 下一次判定查不到组关系，授权立即失效（没有缓存、没有后台回收） |
| 删除组 | 成员与共享记录一起删；不做软删——软删的组仍会被判定查到 |
| 删除 Agent | `revoke_resource()` 清掉它的共享记录，避免「共享给谁」指向幽灵 |
| 删除用户 | 组成员行保留 id，界面显示为已失效；不会静默少一行 |

审计动作：`user_group.created` / `user_group.updated` / `user_group.deleted` /
`user_group.members_replaced`（只记增删的 id）/ `agent.access_updated`。

## 6. 边界（明确不做）

- **嵌套组 / 组继承**：多一层间接就多一种「为什么他能看」的解释成本；
  需要时先加「批量选人」而不是加继承。
- **按人授权**：只做「资源 → 组」。按人授权会把两条路径的回收逻辑分叉，
  目前的需求（一批人共用一个 Agent）用组就够了。
- **组级的角色**：组不是「角色组」，不携带权限点，也不参与 RBAC 判定。
- **共享给别的租户**：`tenant_id` 硬隔离，跨租户一律 404。
- **知识库 / 产物的共享界面**：数据模型已经是 `resource_type` 泛化的，
  判定也走同一处；目前只接了 Agent 的接口与界面。

## 7. 验收

见 `tests/governance/test_user_groups.py`：

1. 组管理需要 `write:members`，`viewer` 只能读组名；
2. 同名组 409，未知成员 422；
3. `read` 共享能看不能开会话；`use` 共享能开会话、能发消息；
4. 被共享者改 Agent 配置仍然 403；
5. 移出组、删组、删 Agent 后授权立即失效（并断言库里没有残留记录）；
6. 共享接口要求对 Agent 的写权限；
7. 组按租户隔离：跨租户按 id 直接读是 404，列表互不可见。
