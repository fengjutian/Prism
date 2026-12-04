# OAuth 授权码登录 / LDAP 登录

> 对标：Octop `api/routers/auth_oauth` / `auth_ldap` / `infra/auth`（见
> [octop-feature-inventory.md](../planning/octop-feature-inventory.md) §10 的 🟡 行）。
> 状态：**OAuth 授权码登录与 LDAP 直接 bind 已实现**（默认关，按需配置）。
> 设计稿：[gap-closing-plan.md](../planning/gap-closing-plan.md) §4.1。

## 1. 问题

平台原本只有三条进台的路：API Key、OIDC（JWT）、用户名密码。

- **OIDC 只认一个 issuer**（`core/config.py` 的 `oidc_issuer` / `oidc_audience` /
  `oidc_jwks_url`），配置上就是「一个平台一个 IdP」——
  想接第二个 IdP，或者想接一个**不做 OIDC** 的 OAuth 服务（GitHub 之类），都接不了；
- **没有 LDAP**。很多企业内网的身份源是 LDAP，接不了 OIDC 就等于接不了。

## 2. 根因

**不是「少写两个登录处理器」，是「认证方式被写死在 Settings 里」。**

`oidc_*` 是三个固定配置项，`oidc_enabled` 要求三项都配好才算开启。
这不是「支持 OIDC」，是「支持**某一个** OIDC 配置」。

## 3. 方案

### 3.1 OAuth 2.0 授权码登录（通用实现，不绑定某一家 IdP）

#### 3.1.1 配置

| 环境变量 | 说明 |
|---|---|
| `OAUTH_LOGIN_ENABLED` | 总开关（默认 `false`） |
| `OAUTH_AUTHORIZE_URL` / `OAUTH_TOKEN_URL` / `OAUTH_USERINFO_URL` | 三个端点，通用实现，不绑定某一家 IdP |
| `OAUTH_CLIENT_ID` / `OAUTH_CLIENT_SECRET` | 客户端凭据 |
| `OAUTH_SCOPES` | 默认 `openid email profile` |
| `OAUTH_REDIRECT_URI` | 回调地址；留空时按请求的 `Origin` 推导为 `<origin>/auth/oauth/callback` |
| `OAUTH_SUBJECT_FIELD` / `OAUTH_EMAIL_FIELD` / `OAUTH_NAME_FIELD` | userinfo 字段映射，默认 `sub` / `email` / `name` |
| `OAUTH_DEFAULT_ROLE` | 首次登录的租户内角色，默认 `viewer` |
| `OAUTH_STATE_TTL_SECONDS` | state 有效期，默认 600 秒 |

#### 3.1.2 流程

1. 登录页点「使用 OAuth 账号登录」→ `GET /api/v1/auth/oauth/start?next=/chat`；
2. 服务端生成 **PKCE（S256）** 与 **签名 state**，返回 `authorize_url`；
3. 浏览器整页跳到 IdP，回跳 `…/auth/oauth/callback?code=…&state=…`；
4. 前端回调页把 `code/state` POST 给 `/api/v1/auth/oauth/callback`；
5. 服务端验 state 签名与 TTL → 兑换 token → 拉 userinfo → 建 `User`
   （`oauth:<sub>`）与默认角色 `Membership` → 签发 `sess_` 会话令牌。

`state` 是**无状态签名令牌**：`base64(payload).hmac`，payload 带 `next`、
`redirect_uri`、PKCE verifier、时间戳与随机 nonce。服务端不存 session，
多副本也能校验。`next` 只接受站内相对路径（`//evil.com` 会被打回 `/chat`）。

#### 3.1.3 安全取舍

- **PKCE 必开**：授权码被截获也无法在别处兑换。
- **state 用 client_secret 签名**：泄漏 secret 才可能伪造 state；
  伪造 state 也只能改 `next`，拿不到别人的身份。
- **首次登录自动建成员**（默认 viewer）：否则登录成功但没有任何权限，
  用户只会看到一片 403。已有成员关系不覆盖。
- **不做 token 刷新**：会话令牌是平台自己的 `sess_`，与 IdP 的 token 生命周期解耦。

### 3.2 LDAP 登录

#### 3.2.1 配置

| 环境变量 | 说明 |
|---|---|
| `LDAP_ENABLED` | 总开关（默认 `false`） |
| `LDAP_URL` | `ldap://host:389` 或 `ldaps://host:636` |
| `LDAP_USER_DN_TEMPLATE` | 必须含 `{username}`，如 `uid={username},ou=people,dc=example,dc=com` |
| `LDAP_DEFAULT_ROLE` | 首次登录的租户内角色，默认 `viewer` |
| `LDAP_TIMEOUT_SECONDS` | 连接/读超时，默认 5 秒 |
| `LDAP_EMAIL_ATTRIBUTE` / `LDAP_NAME_ATTRIBUTE` | 展示用属性，默认 `mail` / `cn` |

#### 3.2.2 依赖与流程

- 依赖 **`ldap3`**（可选）：`pip install 'ldap3>=2.9'`。没装时接口返回 503
  并明确说装什么，不会在导入期崩掉整个服务。
- **adapter + 依赖注入**：不引入重量级 SDK，绑定与校验抽象成可替换的接口，
  测试用假适配器打桩——本地不需要真装 LDAP 服务器。
- 只做**直接 bind**：按模板拼出用户 DN，用用户自己的密码 bind。
  不做「服务账号先搜索再 bind」——那需要一组高权限目录凭据，攻击面更大。
- bind 成功 → 读一次自己的 `mail`/`cn`（读失败只影响展示）→ 建 `User`
  （`ldap:<小写用户名>`）与默认角色成员 → 签发 `sess_` 会话。
- **不存目录密码**：bind 完即丢弃。

### 3.3 统一签发同一种会话

OAuth 与 LDAP 成功后签发的是**与密码登录相同的 `sess_` 令牌**：
认证层只有一条解析路径，前端也只需要处理一种「登录成功」的结果。
会话一律 `sess_` + 数据库存摘要：退出登录即失效，与其他登录方式一致。

### 3.4 默认关闭

`OAUTH_LOGIN_ENABLED` / `LDAP_ENABLED` 默认关。没配 IdP 却开着开关，
会在调用时报错而不是静默失败。

## 4. 接口

| 端点 | 鉴权 | 说明 |
|---|---|---|
| `GET /api/v1/auth/methods` | 公开 | 登录页据此显示入口（password / oidc / oauth / ldap）；**不泄露任何凭据** |
| `GET /api/v1/auth/oauth/start` | 公开 | 返回 `authorize_url` 与 `redirect_uri` |
| `POST /api/v1/auth/oauth/callback` | 公开 | `{code,state}` → 会话令牌 + `next` |
| `POST /api/v1/auth/ldap/login` | 公开 | `{username,password}` → 会话令牌 |

审计：`auth.oauth_login` / `auth.ldap_login`（只记会话与用户 id，不记密码/token）。
登录端点属于「登录前」调用，必须在公开路由白名单里（`tests/identity/test_auth.py`）。

## 5. 前端

- 登录页读取 `/auth/methods`：按开关显示「使用 OAuth 账号登录」与
  「用 LDAP 目录账号登录」（LDAP 复用用户名/密码输入框）。
- OAuth 回调页 `frontend/src/pages/auth/OAuthCallbackPage.tsx`：兑换成功后
  `signInWithToken` 并跳到 state 里的 `next`；错误显示并给回登录入口。

## 6. 边界与明确不做

**边界**

- **只做 OAuth 授权码**：不做 implicit、不做 device code；
- **不做 GitHub（非 OIDC）**这类特例：通用实现走 `oauth_userinfo_url`，
  字段名用 `oauth_subject_field` / `oauth_email_field` / `oauth_name_field` 映射；
- **LDAP 不做组到角色的映射**：认到什么身份就给什么角色
  （`ldap_default_role`，默认 viewer）；
- **免认证端点必须在 `tests/identity/test_auth.py` 的 `public` 集合里显式登记**——
  「免认证」是显式登记的事，不是默认就没人管。

**明确不做**

- **不做 OAuth 登录式提供商（Codex 那类）**：那是「用你的账号换 API 凭据」，
  与「用你的账号登录平台」是两件事；
- **不做多 IdP 并存**：一套 OAuth 配置只对应一个 provider；多 IdP 需要
  多实例或后续扩展（`oidc_providers` 表已在，但是给 OIDC 直连预留的）。
  **不做多租户级 IdP 配置**：IdP 是**平台级**的，不是租户级的
  （租户级 IdP 属于另一件事，见 §4.1 设计稿里的 `OidcProvider` 表）；
- **不做 LDAP over StartTLS**：用 `ldaps://` 或前置代理；
  **不做 LDAP 的 TLS 证书校验自定义**（走驱动，不做 pinning）；
- **不做「未配置 IdP 时自动探测」**：探测要走网络，且猜错比不配更糟；
- **不做多因素认证**：MFA 属于 IdP 侧的事。

## 7. 测试

`backend/tests/identity/test_oauth_ldap.py`（12 条，全程不联网）：

- OAuth：start 生成签名 state + PKCE；MockTransport 完成兑换/拉 userinfo，
  建 `oauth:<sub>` 用户与 viewer 成员并签发会话；篡改 state 422；
  token 端点 400 → 401；未启用 404；`next` 的开放重定向被打回 `/chat`；
- LDAP：假 ldap3 模块注入 → 登录成功建 `ldap:alice` 与成员；
  错误密码 401；未启用 404；缺 DN 模板 503。
- 结构测试：四个登录端点加入公开路由白名单（`test_auth.py`）。
