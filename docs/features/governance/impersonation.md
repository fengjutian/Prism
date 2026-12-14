# 跨租户 impersonation

> 对标：Octop 无对应能力（它没有组织隔离）；本项目按
> [gap-closing-plan.md](../planning/gap-closing-plan.md) §4.2（原文 §7）设计。
> 状态：**已实现**（默认无开关，只有平台超管能发起；read_only / read_write 两种模式）。
> 设计稿：[gap-closing-plan.md](../planning/gap-closing-plan.md) §7。

## 1. 为什么不是「静默切租户」

平台超管排查问题时需要看到目标租户的真实数据，但「切过去」如果没有边界，
就是一条不受约束的后门。这里把它拆成四件事：

1. **必须填原因**（至少 5 个字符）；
2. **限时**：默认 30 分钟、最长 8 小时，过期即失效；
3. **有模式**：`read_only` 下所有非 GET/HEAD/OPTIONS 请求直接 403；
4. **全审计**：授权创建/撤销、会话结束及认证后的读写请求（含只读模式拒绝的写请求）都留痕。

## 2. 数据

| 表 | 作用 |
|---|---|
| `impersonation_grants` | 授权：目标租户（就是 `tenant_id`）、发起人、原因、模式、过期、撤销时间 |
| `impersonation_sessions` | 一次会话：`grant_id` + `imp_` 令牌的 SHA-256（明文只在创建响应出现一次） |

令牌形如 `imp_<32 字节随机>`，与 `sak_` / `sess_` 一样只存摘要。

## 3. 认证层

`get_principal` 在解析凭据时识别 `imp_` 前缀：

- 校验会话未结束、授权未撤销/未过期，否则 401；
- 构造 `Principal{ tenant_id: 目标租户, role: admin, auth_method: "impersonation",
  impersonator: 发起人, impersonation_mode }`；
- **不解析「人」、不让成员关系覆盖角色**——代操作就是代操作；
- 非安全方法：`read_only` → 403 + `impersonation.write(decision=deny)`；
  `read_write` → 放行 + `impersonation.write(decision=allow)`。
  `/api/v1/impersonation/end` 是唯一例外：只读模式也必须能结束会话。

## 4. 接口

| 端点 | 权限 | 说明 |
|---|---|---|
| `POST /api/v1/impersonation/grants` | 平台超管 | `{tenant_id, reason, mode, ttl_minutes, target_user?}` → 一次性令牌 |
| `GET /api/v1/impersonation/grants` | 平台超管 | 跨租户列表（可选 `tenant_id` 过滤） |
| `POST /api/v1/impersonation/grants/{id}/revoke` | 平台超管 | 撤销并结束所有关联会话 |
| `GET /api/v1/impersonation/current` | 登录态 | 当前是否在代操作 |
| `POST /api/v1/impersonation/end` | 登录态 | 结束当前代操作会话（令牌立即失效） |

`/me` 增加 `impersonator` 与 `impersonation_mode`，前端据此显示常驻横幅。
审计动作：`impersonation.grant.created` / `.revoked`、`impersonation.session.ended`、
`impersonation.read` / `impersonation.write`。请求记录包含授权、会话和实际生效的身份。

## 5. 前端

- **常驻横幅**（`WorkspaceShell`）：显示「正在以 X 的身份操作（只读/读写）」与
  「结束代操作」按钮；结束即退出登录（当前令牌已失效）。
- **平台控制台 → 代操作页签**：填目标租户/原因/模式/TTL → 创建，令牌只显示一次；
  列表可撤销。

## 6. 边界

- **不做「无痕」**：所有请求都能从审计还原「谁在什么时候以谁的身份做了什么」。
- **不做跨租户批量操作**：一次授权只对一个租户。
- **不做长期服务账号**：令牌不可续期，过期/撤销即时生效。
- **不能 impersonate 平台超管**：目标只是租户，不指向具体超管。
- **不替代成员体系**：目标租户内的角色仍按 `role=admin` 解释，但审计主体是
  `imp:<grantor>`，不会污染租户成员数据。

## 7. 测试

`backend/tests/identity/test_impersonation.py`（8 条）：

- 创建返回一次性 `imp_` 令牌，列表不回传令牌；
- read_only：能读目标租户数据、写请求 403 且审计 `decision=deny`；
- read_write：可以创建 Agent；
- 撤销 / 过期 / 结束会话后令牌 401；
- 非平台超管（普通 admin）403；
- 授权创建/撤销写审计且不含令牌明文。

前端 `tsc -b` + `vitest` 全绿；迁移由 `test_migrations.py` 校验。
