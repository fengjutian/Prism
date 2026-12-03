# OAuth 授权码登录 / LDAP 登录

> 对标对象：Octop 的 `api/routers/auth_oauth`、`auth_ldap`（本仓功能清单里长期是
> 🟡「只有 OIDC（API Key + JWT）」——见 `docs/features/octop-feature-inventory.md`）
> 状态：**已实现**（后端：OAuth 授权码 + LDAP 绑定 + 统一签发 `sess_` 会话；
> 开关 `OAUTH_LOGIN_ENABLED` / `LDAP_ENABLED` 默认关；前端：登录页入口已接）
> 目标版本：缺口补齐 W4（设计稿见 [gap-closing-plan.md](gap-closing-plan.md) §4.1）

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

### 3.1 OAuth 授权码（通用实现，不绑定某一家 IdP）

标准流程：**start → 跳 IdP → callback → 换 token → 读 userinfo → 建/取用户 → 签发会话**。

- `GET /api/v1/auth/methods`：**免认证**。登录页据此决定显示哪些入口
  （`password` / `oidc` / `oauth` / `ldap`），**不泄露任何凭据**。
- `GET /api/v1/auth/oauth/start`：返回授权链接与 `state`。
  `state` 有 TTL（默认 600s），防重放。
- `POST /api/v1/auth/oauth/callback`：换 token、取 userinfo、
  按 `oauth_subject_field`（默认 `sub`）对齐身份、建/取 `User` 与 `Membership`、
  签发会话。
- **开放重定向防护**：`next` 只允许站内相对路径（`/chat` 开头且不是 `//`），
  挡住 `//evil.com` 这类。

### 3.2 LDAP

- `POST /api/v1/auth/ldap/login`：按 `ldap_user_dn_template` 拼出 DN，
  绑定并校验密码；成功后同样签发 `sess_` 会话。
- **adapter + 依赖注入**：不引入重量级 SDK，
  绑定与校验抽象成可替换的接口，测试用假适配器打桩——
  本地不需要真装 LDAP 服务器。

### 3.3 统一签发同一种会话

OAuth 与 LDAP 成功后签发的是**与密码登录相同的 `sess_` 令牌**：
认证层只有一条解析路径，前端也只需要处理一种「登录成功」的结果。

### 3.4 默认关闭

`OAUTH_LOGIN_ENABLED` / `LDAP_ENABLED` 默认关。没配 IdP 却开着开关，
会在调用时报错而不是静默失败。

## 4. 边界

- **只做 OAuth 授权码**：不做 implicit、不做 device code、不做 PKCE 之外的扩展；
- **不做 GitHub（非 OIDC）**这类特例：通用实现走 `oauth_userinfo_url`，
  字段名用 `oauth_subject_field` / `oauth_email_field` / `oauth_name_field` 映射；
- **LDAP 不做组映射**：认到什么身份就给什么角色
  （`ldap_default_role`，默认 viewer）；
- **会话一律 `sess_` + 数据库存摘要**：退出登录即失效，与其他登录方式一致；
- **免认证端点必须在 `tests/test_auth.py` 的 `public` 集合里显式登记**——
  「免认证」是显式登记的事，不是默认就没人管。

## 5. 明确不做

- **不做 OAuth 登录式提供商（Codex 那类）**：那是「用你的账号换 API 凭据」，
  与「用你的账号登录平台」是两件事；
- **不做 LDAP 的 TLS 证书校验自定义**：走 `ldaps://` 由驱动处理，
  不做 pinning；
- **不做多租户级 IdP 配置**：IdP 是**平台级**的，不是租户级的
  （租户级 IdP 属于另一件事，见 §4.1 设计稿里的 `OidcProvider` 表）；
- **不做「未配置 IdP 时自动探测」**：探测要走网络，且猜错比不配更糟；
- **不做多因素认证**：MFA 属于 IdP 侧的事。
