# SSO Cookie 会话 + CSRF 防护

> 对标：Octop 的 SSO 会话层（见 [octop-feature-inventory.md](../planning/octop-feature-inventory.md) §10 的 🟡 行）。
> 状态：**已实现**（默认关；`COOKIE_SESSION_ENABLED` 一开，cookie 与 CSRF 同时生效）。
> 设计稿：[gap-closing-plan.md](../planning/gap-closing-plan.md) §4.3。

## 1. 问题

浏览器里放 access token 的老做法是 `sessionStorage`
（`frontend/src/api.ts` 的 `tokenStore`）：**JS 读得到**。
一次 XSS 就能把 token 偷走，攻击者拿着它在**有效期内的任何时间**都能用用户的身份调接口。

浏览器发请求时**会自动带上 cookie**。这本来是好事（不用 JS 管理凭据），
但代价是：**任何第三方站点都能用用户的 cookie 向本平台发写请求**——这就是 CSRF。

## 2. 根因

**不是「缺一个 cookie」，是「凭据只有一种载体，没有第二个」。**

现在只有 token 这一条路：要么放 `sessionStorage`（怕 XSS），
要么放 cookie（怕 CSRF）。二选一意味着**必须接受其中一种风险**。

## 3. 方案

### 3.1 cookie 与 CSRF 必须同批做

只上 cookie 不上 CSRF 是**负收益**：把「XSS 能偷 token」换成「任意站点能写」——
攻击难度并没有上升。所以两者由**同一个开关** `COOKIE_SESSION_ENABLED` 控制，
不存在「开了 cookie 但忘了开 CSRF」的中间状态。

### 3.2 双提交 token（double submit）

| 部件 | 载体 | 属性 |
|---|---|---|
| 会话凭据 | `session` cookie | `HttpOnly`（JS 读不到）、`SameSite=Lax`、`Path=/`、`Max-Age=PASSWORD_SESSION_HOURS×3600` |
| CSRF token | `csrf_token` cookie | **故意不是 HttpOnly**、`SameSite=Lax`、`Path=/` |
| 回传 | `X-CSRF-Token` 头 | 前端从 `document.cookie` 读出来放进请求头 |

`csrf_token` 必须能被 JS 读到——双提交 token 的安全性来自
「**攻击者的站点读不到本域的 cookie**」，不是来自「JS 读不到」。
服务端用 `secrets.compare_digest` 逐字节比对头与 cookie。

### 3.3 凭据优先级：Authorization 头 > X-API-Key 头 > Cookie

现有客户端（`sdk/python` 的 Bearer、CLI）**完全不受影响**——它们走的是头，
不受 cookie 影响，也不受 CSRF 校验影响。

服务端在 `app/api/deps.py` 的 `_extract_key` 里取凭据，同时返回
「这份凭据是不是来自 cookie」的标记。**只有来自 cookie 的凭据**才触发 CSRF 校验：

- 用**头**认证的请求 → 不是浏览器自动发的，攻击者伪造不出来 → **不校验**；
- 用 **cookie** 认证的请求 + **安全方法**（GET/HEAD/OPTIONS/TRACE）→ **不校验**；
- 用 **cookie** 认证的请求 + **写方法**（POST/PUT/PATCH/DELETE）→
  必须带 `X-CSRF-Token` 头且与 cookie 逐字节相等，否则 **403**。

### 3.4 为什么是 SameSite=Lax 而不是 Strict

OIDC/OAuth 回调是**跨站导航**（302 落地）。`SameSite=Strict` 会让 cookie 在
302 落地那一步**不被携带**，登录就白做了。`Lax` 只在「跨站 POST」时不带，
而回调是 GET——刚好够用。

### 3.5 校验放在哪：不写纯 ASGI 中间件

校验放在 `app/api/deps.py` 的 `get_principal` 里（那里已经有 `Request`，
能同时读头与 cookie），**放在认证之前**——没有 CSRF 头的 cookie 写请求
根本不该走到「查凭据」那一步。

**不写 `BaseHTTPMiddleware`**：仓库有 SSE 端点，`BaseHTTPMiddleware` 会把它缓冲坏
（见 `app/api/middleware.py` 的模块说明）。

### 3.6 前端

- `frontend/src/api.ts` 新增 `readCsrfToken()`：从 `document.cookie` 读 `csrf_token`；
- 所有请求（`request()` 与手写的 fetch）都带 `credentials:"include"`
  ——默认的 `same-origin` 在前后端不同源时**不会**带 cookie；
- **只有写方法**才加 `X-CSRF-Token` 头：给 GET 加自定义头会让跨域 GET
  变成「非简单请求」，浏览器先发 OPTIONS 预检（`api.ts` 里同一个坑的注释）；
- `frontend/src/stores/auth/index.ts`：cookie 模式下**不把 access token 存进 sessionStorage**
  ——那正是这套机制要消掉的 XSS 窃取面。状态里的 `token` 只作「已登录」标记，
  用 `COOKIE_SESSION_MARKER` 占位；刷新页面后靠 cookie 恢复登录态。

### 3.7 登录与登出

- `POST /api/v1/auth/password/login`：开关开时**额外**种下两个 cookie；
  响应体里的 `access_token` **照旧保留**（现有前端测试与外部脚本不破）；
- `POST /api/v1/auth/password/logout`：吊销会话并清掉两个 cookie。

## 4. 边界

- **默认关闭**：`COOKIE_SESSION_ENABLED=false` 时行为**逐字节不变**
  （cookie 完全不起作用，`enforce_csrf` 直接返回）；
- **`COOKIE_SECURE` 默认 false**：本地 http 调试时 Secure 的 cookie **存不住**，
  表现是「登录成功但下一次请求没身份」；生产走 https 反代时置 true；
- **cookie 会话要求同源**：跨源部署时 `SameSite=Lax` 的 cookie 不会随 XHR 发出，
  这时要用 header 认证；
- **响应体仍返回 access_token**：这是兼容取舍，不是遗漏——
  外部脚本与旧前端仍在用。

## 5. 明确不做

- **不做 refresh token**：会话到期就重新登录；
- **不做「记住我」**：会话时长由 `PASSWORD_SESSION_HOURS` 统一决定；
- **不做 cookie 里的 JWT**：cookie 里放的就是现有的 `sess_` 令牌，
  服务端仍然是「令牌 → 查库 → 撤销」；
- **不做多设备会话管理 UI**：能签发、能撤销，但不做设备列表；
- **不做 CSRF token 的服务端存储**：双提交 token 不需要服务端状态。

## 6. 测试

`backend/tests/identity/test_cookie_session.py`（13 条）：

- 默认关闭：开关默认 false；关闭时登录不种 cookie；
- 登录种 cookie：`session` 是 HttpOnly、`SameSite=Lax`；`csrf_token` **不是** HttpOnly；
  响应体仍有 `access_token`；
- 只带 cookie 也能访问 `/me`（免 token 通道）；
- CSRF：缺 `X-CSRF-Token` → 403；头与 cookie 不一致 → 403；一致 → 201；
  GET 不需要 CSRF 头；
- 头认证不受影响：Authorization 头与 X-API-Key 头的写请求都放行；
  两者都在时 Authorization 优先；
- 登出清 cookie。

> **测试里必须先摘掉 `Authorization` 头**：仓库的 `tests/conftest.py` 里
> `admin_auth` 是 **autouse** 的，会给共用 client 挂上 `Authorization: Bearer <admin key>`。
> 浏览器不会自动加这个头——不摘掉的话测的其实是「头认证」路径，CSRF 分支根本进不去。
> 本文件用 `browser` 夹具做这件事。
