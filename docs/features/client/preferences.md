# 偏好设置（服务端持久化，按人）

> 对标对象：Octop `api/routers/preferences` + `infra/users/preferences.py`（按用户的 JSON 偏好）
> 状态：**已实现**（`users` 表 + `preferences` 表 + 接口 + 前端远端同步）

## 1. 问题

前端的语言与主题原来**只存在浏览器 localStorage 里**：

- `frontend/src/preferences/Preferences.tsx` 用 `agent-platform.language` / `agent-platform.theme` 两个键；
- 换一台设备、换一个浏览器、清一次缓存，用户的设置就没了；
- 服务端**零** `preference` —— 没有表、没有 DTO、没有路由、没有迁移。

这不是「小功能」，它是**多端产品的基础设施**：语言与主题是用户在一个产品里最先表达偏好的两个地方。

第一批做完「偏好能存到服务端」之后，还剩一个更隐蔽的问题：**API Key 模式下偏好是按密钥存的**。

## 2. 根因

不是「忘了存服务端」，而是**服务端没有「用户」这个概念**。

仓库里**没有独立的用户表**。「用户」= 请求时的 `Principal`（`backend/app/core/security.py`）：

| 凭据 | `key_id` 是什么 |
|---|---|
| API Key | `ApiKey.id`——**一把密钥一个身份** |
| OIDC | `oidc:<sub>` |
| 认证关闭 | `anonymous` |

而**一个人通常不止一把密钥**：工作机一把、CI 一把、备份一把。按密钥存偏好，同一个人换个设备登录就看到不同的语言与主题——**这不是「同步慢」，是「数据被切成几份」**。

所以「偏好存哪」这个问题，实际上是在问：**用哪个身份键**。答案必须是「人」，不是「凭据」。

## 3. 方案

### 3.1 「人」是什么：新增 `users` 表

`backend/app/models/entities.py` 的 `User`（继承 `TenantScoped`）：

| 列 | 类型 | 说明 |
|---|---|---|
| `tenant_id` | String(36) | 租户隔离键 |
| `id` | String(36) | 主键 |
| `subject` | String(200) | **租户内**唯一的外部标识 |
| `display_name` | String(120) | 显示名 |
| `auth_source` | String(20) | `oidc` / `api_key` / `local` |
| `created_at` / `updated_at` | DateTime | |

唯一约束 `(tenant_id, subject)`。`subject` 的约定：

| 来源 | `subject` |
|---|---|
| OIDC | `oidc:<sub>` |
| 密钥自动建档 | `api_key:<key_id>` |
| 管理员手工建人 | `local:<任意>` |

**为什么也继承 `TenantScoped`（而不是全局表）。** 仓库有条结构性不变量——**除 `Tenant` 外所有映射类都必须继承 `TenantScoped`**，否则 ORM 的租户过滤管不到它（`backend/tests/identity/test_tenancy_orm.py` 会失败）。这条不变量**不开后门**：`User` 也继承它，于是「同一个人在两个租户里」是**两条独立记录**（租户内唯一，不是全局唯一）——在多租户企业平台里这通常是期望行为，不是缺陷。

### 3.2 密钥绑到人

`ApiKey` 新增 `user_id`（指向 `users.id`）。

- **建密钥时**可以带 `user_id`（`POST /api/v1/api-keys`），绑到已有人；
- **不带就自动建档**：按 `api_key:<key_id>` 建一个人并把密钥绑上去——这样**每把密钥背后都有一个人**，偏好才有归属；
- **事后改绑**：`PATCH /api/v1/admin/tenants/{tenant_id}/api-keys/{key_id}`，**仅平台超管**，只能绑到**同一个租户**里的人（跨租户搬数据是不允许的），写审计（`apikey.rebind_user`）。

### 3.3 偏好的归属键换成 `user_id`

`preferences` 表：

| 列 | 类型 | 说明 |
|---|---|---|
| `tenant_id` | String(36) | 租户隔离键（主键的一部分） |
| `user_id` | String(36) | 归属到**人**（`users.id`），不是归属到某把密钥 |
| `key` | String(120) | 偏好名（如 `language` / `theme`） |
| `value_json` | Text | 值的 JSON 文本；`"null"` 表示已删除 |
| `updated_at` | DateTime | 更新时间 |

主键 `(tenant_id, user_id, key)`。

**租户过滤 + `user_id` 过滤双重生效**：租户过滤管「哪个租户」（自动），`user_id` 管「租户内的哪个人」（显式）——漏一条就是同租户内跨人读偏好。

**`Principal` 增加 `user_id`。** 解析链路在 `backend/app/api/deps.py` 的 `get_principal` 里：

```
认证 → 限流 → set_tenant(principal.tenant_id) → assert_tenant_active
      → resolve_principal_user(db, principal)   ← 这里补上 user_id
      → resolve_membership(db, principal)       ← 覆盖角色，但必须保留 user_id
```

**必须在 `set_tenant()` 之后**：查人、查密钥都受租户过滤保护，租户上下文不对就会查错租户。

- **API Key 模式**：密钥上绑了谁就是谁；没绑（老数据 / 引导密钥）就按 `api_key:<key_id>` 自动建档并回写绑定；
- **OIDC 模式**：按 `oidc:<sub>` 取或建——同一个人两次登录必须是同一条记录；
- **匿名（认证关闭的本地开发）**：按 `local:anonymous` 建一个本地人，这样偏好接口在开发模式下也能用。

**`key_id` 语义一个字没变**：限流、配额、`run.key_id`、审计主体、`membership.subject` 全部继续用它。`user_id` 是**新增**的归属键，不是替换。

### 3.4 接口

`backend/app/api/v1/identity/preference.py`，身份一律取 `Principal.user_id`：

| 端点 | 权限 | 说明 |
|---|---|---|
| `GET /api/v1/preferences` | `read` | 读当前**人**的偏好 |
| `PUT /api/v1/preferences` | `write:preferences` | 整体合并写入；值为 `null` 的键表示删除。返回写入后的完整偏好表 |
| `DELETE /api/v1/preferences/{key}` | `write:preferences` | 删一个偏好（幂等），返回剩余的完整偏好表 |

**`write:preferences` 所有角色都有**（viewer / developer / admin）。它只影响本人界面，不触碰任何共享数据，因此不构成提权路径——这是它能进最宽松角色的唯一理由。

「按人」的视角另有三个端点：

| 端点 | 权限 | 说明 |
|---|---|---|
| `GET /api/v1/users` | `read` | 当前租户里的人（同一个人名下的多把密钥在这里只出现一次） |
| `POST /api/v1/users` | `write:members` | 手工建一个人（`local:` 来源），之后可把多把密钥绑到他名下 |
| `GET /api/v1/admin/tenants/{tenant_id}/users` | **平台超管** | 某租户里的人 + 每人名下的密钥（跨租户读） |
| `PATCH /api/v1/admin/tenants/{tenant_id}/api-keys/{key_id}` | **平台超管** | 把某把密钥改绑到该租户里的某个人；写审计 |

### 3.5 校验

`backend/app/services/identity/preferences.py`：

- 键名必须 `fullmatch(r"[A-Za-z0-9_.:-]{1,120}")`。用 `fullmatch` 而不是 `$`——`$` 会放行 `"abc\n"`（`$` 匹配行尾而不是字符串尾）；而键名会出现在 URL 路径里，放开就等于放开路径穿越；
- 值必须 `json.dumps` 不抛异常，且序列化后 ≤ 64 KiB（防止有人把大 blob 塞进偏好表）；
- 非法一律 422。

`merge` **先整批校验再落库**：一个非法键不会连带把同批次的合法键挡掉。

### 3.6 前端：远端同步 + 本地兜底

`frontend/src/preferences/Preferences.tsx`：

- **登录后拉一次** `GET /preferences`，服务端那份才是「跨设备」的那一份。拉到的值**直接写 state**（不走 `setLanguage` / `setTheme`），避免把刚拉下来的值又 PUT 回服务端；
- **用户改动时写回**服务端（`PUT /preferences`），失败**静默降级**：本地偏好仍然生效，不该因为服务端不可用就打断使用；
- localStorage 仍然保留——没登录、离线、服务端出错时它是唯一可靠的那份；
- 界面上的「已同步到服务端 / 当前只保存在这台设备的浏览器里」（`synced` 标志）让用户知道自己处在哪种状态。

新增页面 `frontend/src/pages/account/SettingsPage.tsx`（路由 `/settings`），侧边导航「管理」组新增「设置」。

**主题的收敛点。** 主题值只有四档：`system` / `light` / `dark` / `midnight`（深黑蓝）。`Preferences.tsx` 把 `system` 展开成具体主题后同时写两个属性：

| 属性 | 取值 | 谁在用 |
|---|---|---|
| `data-theme` | `light` / `dark` / `midnight` | `style.css` 里的调色板、需要具体主题的样式 |
| `data-scheme` | `light` / `dark` | 「深色下换一套颜色」的零散覆盖（`kit.css`、`git.css`）与原生控件 `color-scheme` |

深黑蓝和深色**同属深色系**（`data-scheme="dark"`），所以新增深色主题不需要再把每个 `[data-theme="dark"]` 选择器抄一遍。JS 侧同理：Monaco 之类只能二选一的地方读 `isDark`，不要直接比较 `resolvedTheme === "dark"`。

### 3.7 迁移

`backend/alembic/versions/a7d3f9c15e82_add_users_and_user_preferences.py`（`down_revision = c8e5b1d7a394`）：

1. 建 `users` 表；
2. `api_keys` 加 `user_id` 列；
3. **回填**：为每把已存在的 api_key 建一个 subject=`api_key:<key_id>`、display_name=key.name 的 user，并回填 `api_keys.user_id`；
4. `preferences` 加 `user_id` 列，按 `(tenant_id, owner_key)` 回填：每个不同的 owner_key 建一个 user（owner_key 以 `oidc:` 开头 ⇒ `auth_source=oidc`，否则 `api_key`）；
5. 删 `preferences.owner_key`，改主键为 `(tenant_id, user_id, key)`。

迁移**幂等**，且能在**空库**与**已有数据的库**上跑通（Alembic batch 模式，SQLite / PostgreSQL 都可用）。

## 4. 边界与已知限制

**不做什么：**

- **不做偏好模板 / 租户默认值。**
- **不把偏好当成配置下发。** 偏好是「这个人的」，不是「这个租户的策略」。
- **不改 `memberships`。** `Membership.subject` 仍与 `Principal.key_id` 对齐——成员关系管的是「这个身份在租户里是什么角色」，与「这个人是谁」是两件事。

**已知限制：**

- 偏好表**没有 TTL**，会一直留着。值有 64 KiB 上限，但条数没有上限——当前是个人设置，量级可控。
- 值的 JSON 文本没有加密。偏好里**不应该**放凭据（放进去等于把凭据明文存库）；真要放凭据，用 `Secret` 表。
- **密钥与人不是自动合并的**：两把密钥默认建两个人。要让它们共享偏好，管理员得显式改绑（或者建密钥时直接带 `user_id`）。这是刻意的：自动按名字/备注猜「同一个人」会绑错，而绑错了的代价是**一个人看到两套偏好**且很难察觉。
- 改绑之后，偏好**跟着人走**：密钥改绑到另一个人后，原来的偏好留在原来那个人名下，新的人看到的是自己的那套。

## 5. 实现位置

| 位置 | 内容 |
|---|---|
| `backend/app/models/entities.py` | `User` 表（`TenantScoped`）、`ApiKey.user_id`、`Preference.user_id` |
| `backend/alembic/versions/a7d3f9c15e82_add_users_and_user_preferences.py` | 迁移（建表 + 回填 + 改主键） |
| `backend/app/services/identity/users.py` | `UserService`：取或建人、密钥绑定、列表、改绑、`resolve_principal_user` |
| `backend/app/services/identity/preferences.py` | `PreferenceService`：按 `user_id` 读 / 合并 / 删 + 校验 |
| `backend/app/api/v1/identity/preference.py` | 3 个端点（身份取 `Principal.user_id`） |
| `backend/app/api/v1/identity/auth.py` | `GET /api/v1/users`、`POST /api/v1/users`；建密钥可带 `user_id` |
| `backend/app/api/v1/operations/admin.py` | 租户里的人、改绑密钥到人 |
| `backend/app/api/deps.py` | `resolve_principal_user` 的调用点（`set_tenant` 之后） |
| `backend/app/core/security.py` | `Principal.user_id`；`write:preferences` 权限点（所有角色都有） |
| `backend/app/schemas/dto.py` | `PreferenceRead` / `PreferenceUpdate` / `UserRead` / `UserCreate` |
| `frontend/src/preferences/Preferences.tsx` | 远端同步 + 本地兜底 |
| `frontend/src/pages/account/SettingsPage.tsx` | 设置页 |
| `backend/tests/identity/test_user_preferences.py` | 按人存储：多把密钥共享偏好、跨租户隔离、迁移回填 |
| `backend/tests/identity/test_preferences.py` | 读写、删除、校验、隔离、权限 |

## 6. 测试

`backend/tests/identity/test_preferences.py`（22 条）覆盖：

1. 写 → 读回，值相等；多次写不同键互不影响；
2. 值为 `null` ⇒ 删除该键；
3. 非法键（空串、超长、含空格/控制字符）⇒ 422；
4. 值不可 JSON 序列化 ⇒ 422（这一条只能在**服务层**触发——能发到 HTTP 接口上的 body 天然是 JSON、一定可序列化，所以用例直接调 `PreferenceService.merge` 传 `set`）；
5. **隔离**：身份 A 写偏好，身份 B 读不到；
6. 权限：viewer 也能 PUT（`write:preferences` 所有角色都有）；无凭据 ⇒ 401；
7. 非 JSON 的值原样存取（嵌套 dict、列表、中文）。

`backend/tests/identity/test_user_preferences.py`（27 条）覆盖「按人」：

1. 同一个人用**两把绑定到同一 user 的密钥**登录 → 看到的偏好完全一致（写一把、用另一把读）；
2. 两把绑定到**不同 user** 的密钥 → 偏好互相看不到；
3. OIDC 同一 subject 两次登录 → 同一个 user、同一套偏好；
4. `preferences` 查询**按 user_id 显式过滤**，A 用户读不到 B 用户的偏好（租户过滤 + user 过滤双重生效）；
5. **跨租户隔离**：同一个 user subject 在两个租户里是两条独立记录，偏好互不可见；
6. 迁移在**已有数据的库**上跑通（先建老 schema + 插入 preferences/api_keys 行，再 upgrade，验证回填正确）；
7. 迁移在**空库**上跑通；
8. 改绑密钥到别的 user 后，偏好跟着 user 走；
9. `test_every_mapped_class_has_tenant_id` 仍然通过（`User` 继承 `TenantScoped`）。
