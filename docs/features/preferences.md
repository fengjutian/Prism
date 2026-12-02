# 偏好设置（服务端持久化）

> 对标对象：Octop `api/routers/preferences` + `infra/users/preferences.py`（按用户的 JSON 偏好）
> 状态：**已实现**（表 + 接口 + 前端远端同步）

## 1. 问题

前端的语言与主题原来**只存在浏览器 localStorage 里**：

- `frontend/src/preferences/Preferences.tsx` 用 `agent-platform.language` / `agent-platform.theme` 两个键；
- 换一台设备、换一个浏览器、清一次缓存，用户的设置就没了；
- 服务端**零** `preference` —— 没有表、没有 DTO、没有路由、没有迁移。

这不是「小功能」，它是**多端产品的基础设施**：语言与主题是用户在一个产品里最先表达偏好的两个地方。

## 2. 根因

不是「忘了存服务端」，而是**服务端没有「用户」这个概念**。

仓库里**没有独立的用户表**。「用户」= 请求时的 `Principal`（`backend/app/core/security.py`）：

| 凭据 | `key_id` 是什么 |
|---|---|
| API Key | `ApiKey.id`——**一把密钥一个身份** |
| OIDC | `oidc:<sub>` |
| 认证关闭 | `anonymous` |

`Membership.subject` 与 `Principal.key_id` 对齐，这是当前唯一近似「用户 id」的东西。

所以「偏好存哪」这个问题，实际上是在问：**用哪个身份键**。

## 3. 方案

### 3.1 存储：租户 + 身份

新表 `preferences`（`backend/app/models/entities.py`）：

| 列 | 类型 | 说明 |
|---|---|---|
| `tenant_id` | String(36) | 租户隔离键 |
| `owner_key` | String(200) | 与 `Principal.key_id` 对齐 |
| `key` | String(120) | 偏好名（如 `language` / `theme`） |
| `value_json` | Text | 值的 JSON 文本；`"null"` 表示已删除 |
| `updated_at` | DateTime | 更新时间 |

主键 `(tenant_id, owner_key, key)`。迁移 `c8e5b1d7a394_add_preferences.py`。

**为什么是租户作用域。** 仓库有条结构性不变量——**除 `Tenant` 外所有映射类都必须继承 `TenantScoped`**，否则 ORM 的租户过滤管不到它（`backend/tests/test_tenancy_orm.py` 会失败）。偏好表一开始是按身份全局存的，打破了这条不变量。

改成租户作用域之后：

- 租户过滤自动生效，不必在每条查询里手工记得按 `owner_key` 过滤；
- 不同租户可以有各自的默认语言与主题——在多租户企业平台里这通常是**期望**行为，不是缺陷。

**`owner_key` 仍然要显式带。** 租户过滤管「哪个租户」，`owner_key` 管「租户内的哪个人」——漏一条就是同租户内跨身份读偏好。

### 3.2 接口

`backend/app/api/preference_routes.py`，身份一律取 `Principal.key_id`：

| 端点 | 权限 | 说明 |
|---|---|---|
| `GET /api/v1/preferences` | `read` | 读当前身份的偏好 |
| `PUT /api/v1/preferences` | `write:preferences` | 整体合并写入；值为 `null` 的键表示删除。返回写入后的完整偏好表 |
| `DELETE /api/v1/preferences/{key}` | `write:preferences` | 删一个偏好（幂等），返回剩余的完整偏好表 |

**`write:preferences` 所有角色都有**（viewer / developer / admin）。它只影响本人界面，不触碰任何共享数据，因此不构成提权路径——这是它能进最宽松角色的唯一理由。

### 3.3 校验

`backend/app/services/preferences.py`：

- 键名必须 `fullmatch(r"[A-Za-z0-9_.:-]{1,120}")`。用 `fullmatch` 而不是 `$`——`$` 会放行 `"abc\n"`（`$` 匹配行尾而不是字符串尾）；而键名会出现在 URL 路径里，放开就等于放开路径穿越；
- 值必须 `json.dumps` 不抛异常，且序列化后 ≤ 64 KiB（防止有人把大 blob 塞进偏好表）；
- 非法一律 422。

`merge` **先整批校验再落库**：一个非法键不会连带把同批次的合法键挡掉。

### 3.4 前端：远端同步 + 本地兜底

`frontend/src/preferences/Preferences.tsx`：

- **登录后拉一次** `GET /preferences`，服务端那份才是「跨设备」的那一份。拉到的值**直接写 state**（不走 `setLanguage` / `setTheme`），避免把刚拉下来的值又 PUT 回服务端；
- **用户改动时写回**服务端（`PUT /preferences`），失败**静默降级**：本地偏好仍然生效，不该因为服务端不可用就打断使用；
- localStorage 仍然保留——没登录、离线、服务端出错时它是唯一可靠的那份；
- 界面上的「已同步到服务端 / 当前只保存在这台设备的浏览器里」（`synced` 标志）让用户知道自己处在哪种状态。

新增页面 `frontend/src/pages/SettingsPage.tsx`（路由 `/settings`），侧边导航「管理」组新增「设置」。

## 4. 边界与已知限制

**不做什么：**

- **不引入独立的用户表。** 补 `users` 表（真正的「按人」）是另一件事——它会牵动 `memberships.user_id` 的迁移。Octop 那边有 `infra/users/`，本仓没有；本批次先把「偏好能存到服务端」这件事做完。
- **不做偏好模板 / 租户默认值。**
- **不把偏好当成配置下发。** 偏好是「这个人的」，不是「这个租户的策略」。

**已知限制：**

- **API Key 模式下 `owner_key` 是密钥 id**——一把密钥一个身份。同一个人用两把密钥登录会看到**两套**偏好。这是当前身份模型的必然结果，不是 bug；文档里写明了。OIDC 模式下 `owner_key` 是 `oidc:<sub>`，是真正的「按人」。
- 偏好表**没有 TTL**，会一直留着。值有 64 KiB 上限，但条数没有上限——当前是个人设置，量级可控。
- 值的 JSON 文本没有加密。偏好里**不应该**放凭据（放进去等于把凭据明文存库）；真要放凭据，用 `Secret` 表。

## 5. 实现位置

| 位置 | 内容 |
|---|---|
| `backend/app/models/entities.py` | `Preference` 表（`TenantScoped`） |
| `backend/alembic/versions/c8e5b1d7a394_add_preferences.py` | 迁移 |
| `backend/app/services/preferences.py` | `PreferenceService`：读 / 合并 / 删 + 校验 |
| `backend/app/api/preference_routes.py` | 3 个端点 |
| `backend/app/core/security.py` | `write:preferences` 权限点（所有角色都有） |
| `backend/app/schemas/dto.py` | `PreferenceRead` / `PreferenceUpdate` |
| `frontend/src/preferences/Preferences.tsx` | 远端同步 + 本地兜底 |
| `frontend/src/pages/SettingsPage.tsx` | 设置页 |
| `backend/tests/test_preferences.py` | 读写、删除、校验、隔离、权限 |

## 6. 测试

`backend/tests/test_preferences.py`（22 条）覆盖：

1. 写 → 读回，值相等；多次写不同键互不影响；
2. 值为 `null` ⇒ 删除该键；
3. 非法键（空串、超长、含空格/控制字符）⇒ 422；
4. 值不可 JSON 序列化 ⇒ 422（这一条只能在**服务层**触发——能发到 HTTP 接口上的 body 天然是 JSON、一定可序列化，所以用例直接调 `PreferenceService.merge` 传 `set`）；
5. **隔离**：身份 A 写偏好，身份 B 读不到；
6. 权限：viewer 也能 PUT（`write:preferences` 所有角色都有）；无凭据 ⇒ 401；
7. 非 JSON 的值原样存取（嵌套 dict、列表、中文）。
