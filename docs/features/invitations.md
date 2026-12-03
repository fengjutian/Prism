# 成员邀请

> 对标：Octop `api/routers/invites` + `infra/users`（见
> [octop-feature-inventory.md](octop-feature-inventory.md) §10 的 🟡 行）。
> 状态：**已实现**（创建 / 列表 / 撤销 / 接受；令牌一次性、只存摘要）。
> 设计稿：[gap-closing-plan.md](gap-closing-plan.md) §4.2。

## 1. 问题

`POST /memberships` 要求管理员**事先知道对方的 IdP subject**
（如 `oidc:github|12345`）——但对方还没登录过，管理员根本不知道那个 sub。
于是加成员这件事只能等对方先登录、把 subject 抄下来、再手工填。

## 2. 方案

### 2.1 令牌

- 令牌形如 `inv_<32 字节随机>`，**只存 SHA-256**（与 API Key / 密码会话一致）。
- **明文只在创建响应里出现一次**；列表接口永远不返回。
- 一次性：接受后写 `accepted_at`；过期（默认 7 天，最多 30 天）不可用；撤销即删除。

### 2.2 接受时绑定身份

接受者必须**已登录**（OIDC 或账号密码）。subject 由服务端从认证主体取
（`oidc:<sub>` / `local:<subject>`），**不接受请求体自带 subject**——
否则拿到令牌的人可以冒充任意身份。API Key 是凭据不是人，一律拒绝（422）。

幂等且防提权：已经是成员时只把邀请标记为已接受，**不修改已有角色**——
否则任何人都能借一个 admin 邀请把自己提权。

### 2.3 租户范围

邀请属于创建它的租户，列表/撤销/接受都在当前租户内查找；
跨租户令牌一律 404。接受成功后写 `memberships`，下一次请求的角色解析即生效
（`resolve_membership` 按 subject 覆盖凭据里的角色）。

## 3. 接口

| 端点 | 权限 | 说明 |
|---|---|---|
| `POST /api/v1/memberships/invitations` | `write:members` | 创建，返回一次性令牌 |
| `GET /api/v1/memberships/invitations` | `write:members` | 列表（不含令牌） |
| `DELETE /api/v1/memberships/invitations/{id}` | `write:members` | 撤销 |
| `POST /api/v1/auth/invitations/accept` | 登录身份 | 接受邀请（OIDC / 密码） |

审计：`membership.invitation.created` / `.revoked` / `.accepted`。
创建审计只记角色、来源与**邮箱域名**，不记令牌与完整邮箱。

## 4. 前端

- 组织页新增「邀请」页签（`frontend/src/features/organization/InvitationsPanel.tsx`）：
  填邮箱 / 角色 / 身份来源 / 有效期 → 创建；成功后把令牌显示一次（可复制）；
  列表可撤销。
- 公开路由 `/invite?token=…`（`frontend/src/pages/InvitePage.tsx`）：
  未登录时把令牌存进 `sessionStorage`，登录后自动跳回来接受；
  接受成功显示角色并进入工作区。

## 5. 边界

- **不发邮件**：令牌由管理员自行转发（与 Octop 的邀请一致的最小集合）。
- **不做邀请审批/配额**：数量由 `write:members` 权限约束。
- **不做跨租户邀请**：邀请只在创建它的租户内有效。
- **不校验邮箱与 IdP claim 的一致性**：token 即凭证；邮箱只用于管理员辨认。
- **LDAP 身份来源暂不可接受**：`provider=ldap` 可以先建邀请，但接受目前只认
  OIDC / 密码登录（LDAP 登录见 §gap-closing-plan 4.1，尚未落地）。

## 6. 实现位置

| 关注点 | 位置 |
|---|---|
| 服务 | `backend/app/services/invitations.py` |
| 接口 | `backend/app/api/invitation_routes.py` |
| DTO | `backend/app/schemas/invitation_dto.py` |
| 模型 | `backend/app/models/entities.py`（`MembershipInvitation`，迁移已存在） |
| 前端 | `frontend/src/features/organization/InvitationsPanel.tsx`、`frontend/src/pages/InvitePage.tsx` |

## 7. 测试

`backend/tests/test_invitations.py`（8 条）：

- 创建 → 201、令牌 `inv_` 前缀、列表不回传令牌；
- 接受 → 成员关系建立、`/me` 角色变为邀请角色；
- 一次性：重复接受 422；
- 已有成员不被提权（邀请 admin，结果仍是 viewer）；
- 过期 422；撤销后 404；API Key 接受 422；viewer 创建 403；
- 审计记录存在且不含令牌明文。

前端 `frontend/src/features/organization/InvitationsPanel.test.tsx`（1 条）：
列表渲染邮箱、角色、状态。
