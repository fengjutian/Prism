# 管理员后台（平台超管控制台）

<!-- acceptance: cross-tenant-admin-view status: implemented -->
验收状态：**跨租户管理员视图已落地**（[验收证据](../../acceptance/evidence/cross-tenant-admin-view.md)）

> 对标对象：Octop `api/routers/admin` + `api/routers/personas`
> 状态：**已实现**（跨租户概览、租户、成员、密钥、审计、租户启停 + 前端控制台页）

## 1. 问题

仓库里原先**没有管理员后台**。管理面散在各处，而且几乎全是「本租户视角」：

| 面 | 端点 | 视角 |
|---|---|---|
| 组织与成员 | `POST /tenants`、`/memberships` | 本租户 |
| API 密钥 | `/api-keys` | 本租户 |
| 凭据 | `/secrets` | 本租户 |
| 审计 | `GET /audit-logs` | 本租户 |
| 用量与成本 | `GET /usage/platform` | **跨租户**（唯一一处） |

于是平台运营者想回答「现在有几个租户、分别用了多少、谁在管」这类问题，只能：

- 挨个租户登录、挨个页面看；
- 或者直接连数据库跑 SQL。

第二个尤其糟糕：它绕过了平台的审计链，也绕过了「停用租户」这类操作应有的记录。

## 2. 根因

不是「少一个页面」，而是**缺一个跨租户的读身份**。

租户隔离是这套系统的地基：`backend/app/db/tenancy.py` 给所有 SELECT 注入 `with_loader_criteria`，让每个租户只看得见自己的数据。这条规则对**租户内的协作**是对的，但它同时意味着：**平台层没有一条合法的路径去看全局**。

平台超管这个身份早就存在（`api_keys.is_platform_admin`），但它只有两处用途（跨租户看用量、装插件），没有一套完整的管理面。

## 3. 方案

### 3.1 统一超管闸门

`backend/app/api/deps.py`：

```python
def require_platform_admin(principal: Principal = Depends(get_principal)) -> Principal:
    if not principal.platform_admin or principal.role != "admin":
        raise AppError(ErrorCode.FORBIDDEN, "该操作仅限平台超管", status_code=403)
    return principal
```

两条都要满足：

- `platform_admin` 标记——**只能由引导流程或运维直接改库授予，仓库里没有任何 API 能写它**；
- 租户内角色是 admin。

原先这个判定散在两处（`api/v1/operations/usage.py` 与 `api/v1/tools/plugin_market.py` 的 `_require_platform_admin`），现在收成一处依赖。

### 3.2 跨租户读怎么绕过 ORM 租户过滤

`backend/app/db/tenancy.py` 的 `do_orm_execute` 钩子给所有 SELECT 注入 `with_loader_criteria(TenantScoped, ...)`，但它留了一条白名单：`execution_options` 里带 `include_all_tenants` 就直接 return。

`backend/app/services/operations/admin.py` 把所有跨租户读集中在这里，六处显式声明：

```python
select(Membership).where(...).execution_options(**{INCLUDE_ALL_TENANTS: True})
```

**必须显式声明**，不能靠「忘了加过滤就等于没隔离」这种默认安全——跨租户读是少数派，默认应当是隔离。

`Tenant` 表本身不是 `TenantScoped`（它就是隔离边界），所以查租户列表**不需要**加这个开关，天然跨租户。

### 3.3 接口表

全部 `Depends(require_platform_admin)`：

| 端点 | 说明 |
|---|---|
| `GET /api/v1/admin/overview` | 平台级计数：租户、启用租户、密钥、成员、工具定义、运行、产物、审计 |
| `GET /api/v1/admin/tenants` | 全部租户 + 每个租户的成员数与密钥数 |
| `GET /api/v1/admin/tenants/{tenant_id}/members` | 某个租户的成员（跨租户读） |
| `GET /api/v1/admin/tenants/{tenant_id}/api-keys` | 某个租户的密钥（跨租户读） |
| `PATCH /api/v1/admin/tenants/{tenant_id}` | 启用/停用租户，**写审计** |
| `GET /api/v1/admin/audit-logs` | 跨租户审计日志，`limit`≤200 / `offset`，时间倒序 |

密钥接口**只返回摘要与前缀**：库里本来就只有 SHA-256 摘要，DTO 里连摘要字段都没有。

停用租户时**不许停用当前超管自己所在的租户**——那会把所有人锁在外面，连想把它改回来的人都进不去（返回 409）。状态变更与审计记录在**同一次事务**里提交，避免「改了但没记」。

### 3.4 前端控制台

- `frontend/src/pages/administration/AdminPage.tsx` + `frontend/src/features/admin/AdminPanel.tsx`；
- 路由 `/admin`（`frontend/src/App.tsx`）；
- 侧边导航「管理」组新增「平台管理」（`frontend/src/routes/navigation.tsx`）；
- 非超管访问时显示提示而不是空白页——界面的显隐只是省事，**真正的闸门在服务端**。

## 4. 边界与已知限制

**不做什么：**

- **本版不给超管「以某个租户的身份登录」**（impersonation）。它需要一套完整的
  「以他人身份操作」的审计语义（限时、只读/读写、双主体审计、UI 横幅）；
  **已立项为 V1.2，见 [planned-backlog.md](../planning/planned-backlog.md) §7**。
- **不提供其它跨租户写操作**（比如「把这把密钥从 A 租户迁到 B 租户」）。跨租户读可以，
  跨租户写是另一回事；impersonation 立的是「显式、限时、可审计」的例外，不是通用能力。
- **不改租户的名字与 id**。`PATCH /admin/tenants/{id}` 的 body 里只有 `status` 一个字段：能停用，但不该顺手改名。
- **不提供用户管理**。仓库里**没有独立的用户表**——「用户」= 请求时的 `Principal`（API Key 模式下 `key_id` 是密钥 id，OIDC 模式下是 `oidc:<sub>`）。成员管理仍然是通过 `Membership`（subject → 角色）完成的。

**已知限制：**

- 平台超管**只能由运维直接改库授予**。引导流程生成的第一个 admin 密钥自带这个标记，之后没有任何 API 能加。这是有意的：能授予「看所有租户」的能力，本身就该是运维的特权。
- `PATCH /admin/tenants/{id}` 停用的是**整个租户**：该租户的所有请求立即被拒（`services/identity/tenants.py` 的 `assert_tenant_active`）。这是刻意的粗粒度——平台层面的「关掉一个客户」就是全部关掉。

## 5. 实现位置

| 位置 | 内容 |
|---|---|
| `backend/app/api/deps.py` | `require_platform_admin` |
| `backend/app/services/operations/admin.py` | `AdminService`：全部跨租户查询集中在这里 |
| `backend/app/api/v1/operations/admin.py` | 6 个管理端点 |
| `backend/app/core/security.py` | `Principal.platform_admin` 字段（早已存在） |
| `frontend/src/features/admin/AdminPanel.tsx` | 控制台界面 |
| `backend/tests/operations/test_admin_routes.py` | 权限、跨租户可见性、租户启停、审计 |

## 6. 测试

`backend/tests/operations/test_admin_routes.py`（18 条）覆盖：

1. 非平台超管 ⇒ 403（普通租户 admin、有 membership 的 admin 都要试）；
2. 平台超管能跨租户看到：建两个租户、各自加成员与密钥，超管列表里都能看到，计数正确；
3. **平台超管不能被 membership 覆盖掉超管标记**——`services/identity/tenants.py` 的 `resolve_membership` 重建 `Principal` 时必须把 `platform_admin` 原样带过去（这是本次修掉的一个真 bug：原先重建时没传，标记被静默丢弃）；
4. 停用租户生效；停用**当前超管所在租户** ⇒ 409；
5. 审计：停用租户写了审计记录。

测试写法提醒：`ApiKeyService.create` **没有** `platform_admin` 参数，超管 fixture 要直接改库里的 `api_keys.is_platform_admin`；而且它**必须显式依赖 `admin_auth`**（那个 autouse fixture 会设置请求头），否则 Authorization 头会被盖回普通 admin。
