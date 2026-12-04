# 成员邀请 / 角色管理

> 状态：**✅ 已实现**（创建 / 列表 / 撤销 / 接受；令牌一次性、只存 SHA-256 摘要；
> 另补上「移除最后一个 admin 成员」的拦截）。
> 设计稿：[gap-closing-plan.md](../planning/gap-closing-plan.md) §4.2；表结构见
> `backend/app/models/entities.py:1530`（`MembershipInvitation`）。

## 1. 问题

`POST /memberships` 要求管理员**事先知道对方的 IdP subject**
（如 `oidc:github|12345`）——但对方还没登录过，管理员根本不知道那个 sub。
手工加人在实践中只对「已经用过平台的人」成立：新人进不来。

## 2. 根因

三件事叠在一起，缺一不可：

1. **成员关系以 subject 为身份键**（`backend/app/models/entities.py:805` 的 `Membership`），
   而 subject 是 IdP 侧的身份串，只有**登录之后**才存在。
2. **邀请表不能预存 subject**：预存了，就等于要求管理员先知道答案——邀请退化成
   `POST /memberships` 的另一层包装，什么也没解决。所以表里只记
   `email + provider + role`。
3. **接受邀请的那一刻，对方可能还没登录过**：平台**根本不知道**他的 sub。

所以真正的坑不是「怎么生成一次性令牌」，而是**接受时怎么把「一个人」和「一个身份」
对上号**，并保证对上之后 `Membership.subject` 与登录时的 `Principal.key_id`
**字面一致**——对不上，成员关系就永远不会生效（角色既不生效，审计也串不起来）。

## 3. 方案

### 3.1 令牌

- `inv_<32 字节 urlsafe 随机>`；**库里只存 SHA-256 摘要**
  （与 `ApiKey.key_hash`、`PasswordSession.token_hash` 同一口径），
  **明文只在创建响应里出现一次**，之后任何接口都拿不到。
- 一次性：接受后写 `accepted_at`；可撤销（撤销 = 删行，表里没有 `revoked_at` 列）；
  默认 72 小时，上限 30 天。

### 3.2 接受时认领身份（`backend/app/services/identity/membership_invitations.py:197`）

按**邮箱**找平台**已经知道的**身份，找到的 subject 直接拿来建成员关系：

1. 先在邀请所属租户里按邮箱找人；
2. 再跨租户按邮箱找——身份是**全局**的：同一个 IdP 账号在多个租户里是同一个人，
   他的 `oidc:<sub>` 在任何租户都该是同一个字符串；
3. 都找不到 → **明确 409**，提示「先登录一次，或由管理员先建一个带该邮箱的账号」。

**绝不猜 subject**：猜出来的 subject 与登录时的 `Principal.key_id` 对不上，
成员关系就是一条永远不生效的死数据。所以配套补了两处「把邮箱记下来」：

- OIDC 登录时记下 `email` claim（`backend/app/core/oidc.py` → `backend/app/core/security.py`
  的 `Principal.email` → `backend/app/services/identity/users.py:134` 的 `get_or_create`）；
- 管理员手工建人时可以登记邮箱（`backend/app/api/v1/identity/auth_routes.py` 的 `POST /users`）。

### 3.3 接口（`backend/app/api/v1/identity/invitation_routes.py`）

| 端点 | 权限 | 说明 |
|---|---|---|
| `POST /api/v1/invitations` | `write:members` | body `{email, role?, provider?, expires_in_hours?}`；响应**一次性**返回明文令牌 |
| `GET /api/v1/invitations` | `read` | 分页列表（`Page[InvitationRead]`），**不含令牌** |
| `POST /api/v1/invitations/{id}/revoke` | `write:members` | 撤销 |
| `POST /api/v1/invitations/accept` | **公开** | 只凭 `{token}` 接受；**唯一不需要登录态的端点** |

接受端点公开，是因为它**靠一次性令牌自证身份**——这正是邀请存在的意义：
管理员事先不知道对方的 sub，对方也不必先有账号。其余三个端点各自挂
`require_permission(...)`，`backend/tests/test_auth.py` 的结构性防呆用例
（`test_every_api_route_requires_authentication`）把接受端点列入 `public` 白名单。

### 3.4 审计与冲突口径

- 审计动作：`membership.invite` / `membership.invite_accept` / `membership.invite_revoke`。
  **先审计后执行**，失败也留痕：创建/撤销的意图先落库再动数据，失败的接受记 `deny`。
  审计里**不记令牌**，邮箱也只记域名。
- 重复接受 → **409**；已过期 → **422**；令牌不存在/已撤销 → **404**；
  已是本租户成员 → **409**（明确冲突，不是 500）。
- 并发接受同一个邀请 → 唯一约束挡住其中一个，回读已存在的那条（照
  `backend/app/services/identity/users.py:134` 的 `IntegrityError` → 回读写法），不打成 500。

### 3.5 跨租户

接受请求里**没有任何租户参数**：租户一律取自邀请行，拿到令牌也进不了别的租户。
令牌查找是显式的跨租户读（令牌本身就是要加入那个租户的凭据），
之后的写入全部落回邀请自己的租户，审计也不例外。

### 3.6 顺带补上的洞：移除最后一个 admin 成员

原来只防了「停用最后一把 admin **密钥**」（`backend/app/services/identity/api_keys.py:193`），
**没有防「删掉/降级最后一个 admin 成员**」——邀请功能一落地，这个洞就很明显。
现在 `backend/app/api/v1/identity/tenant_routes.py:41` 的 `_ensure_not_last_admin` 拦住了两种操作
（删除、降级），一律 **409**，并写一条 `decision="deny"` 的审计。

## 4. 边界

- **接受要求平台已经认识这个邮箱**：邀请解决「管理员不知道 sub」，不解决
  「凭空建号」。对方没登录过、平台也不认识他 → 409，让他先登录一次。
- **已是成员时不覆盖现有角色**（只报冲突），邀请不能用来提权。
- **一次邀请 = 一个租户**：跨租户邀请不在本批范围。
- **列表不回传令牌**，令牌只在创建响应里出现一次——丢了就重新发一张。
- **接受端点没有独立限流**：令牌是 256 位随机串，暴力猜不中；真要加限流，
  得先想清楚共享桶会不会误伤正常用户。

## 5. 明确不做

1. **不发邮件**：仓库没有邮件基建（SMTP 配置 + 发送服务都是隐藏成本）。
   本批只生成一次性令牌，**由管理员自行转发**。
2. **不做邀请审批 / 邀请数量配额**：能不能发邀请由 `write:members` 权限兜底。
3. **不做跨租户邀请、不做「邀请即建号」**：租户只认邀请行，身份只认平台已知的账号。

## 6. 实现位置

| 关注点 | 位置 |
|---|---|
| 服务 | `backend/app/services/identity/membership_invitations.py` |
| 接口 | `backend/app/api/v1/identity/invitation_routes.py` |
| DTO | `backend/app/schemas/invitation_dto.py` |
| 最后一个 admin 拦截 | `backend/app/api/v1/identity/tenant_routes.py` |
| 邮箱认领所需的最小改动 | `backend/app/services/identity/users.py`、`backend/app/core/security.py`、`backend/app/core/oidc.py`、`backend/app/schemas/dto.py` |

## 7. 测试

`backend/tests/test_membership_invitations.py`：创建（明文只出现一次、库里只有摘要）、
列表（不含令牌）、公开接受、接受后登录角色生效、一次性、过期、未知令牌、
撤销、已是成员不覆盖角色、跨租户归属、审计与失败留痕、
以及「最后一个 admin 成员」删除/降级被拒（409）与有第二个 admin 时可删。
