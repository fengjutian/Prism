# 首启向导与 TLS

> 对标对象：Octop 的「首启设置向导 / 密码文件 / TLS」（`infra/setup`、`api/routers/setup`、`tls`；
> 本仓功能清单里长期是 🟡「首启向导与 TLS 未做（只有 bootstrap admin key）」——
> 见 `docs/features/planning/octop-feature-inventory.md`）
> 状态：**已实现**（后端：`GET /setup/status` + `POST /setup/admin`；密码文件：
> `BOOTSTRAP_ADMIN_PASSWORD_FILE`，见 §3.3.1；TLS：nginx 反代方案，
> 配置文件已就位；前端：Web 与桌面共用的登录入口已接首启向导。）
> 目标版本：缺口补齐 W4（设计稿见 [gap-closing-plan.md](../planning/gap-closing-plan.md) §4.3）

## 1. 问题

平台此前只有一条进台的路：`main.py` 启动时生成一把 `oak_...` 密钥
**打印到日志**里。

日志会进采集系统、会进备份、会被人翻——**凭据躺在日志里不是好设计**。
另一条路 `BOOTSTRAP_ADMIN_PASSWORD` 默认是 `admin`——**平台出厂就带着一个公开的默认口令**。

两条路都不成体统：没有「系统初始化了没有」的状态位，
没有一条让运维当场把初始账号设掉的路径，也没有 TLS。

## 2. 根因

不是「少写一个页面」，是**从来没把「第一次启动」当成一个状态来对待**。

`grep /setup|first_run|wizard|onboard` 在 `backend/app` 零命中；
初始化状态只能靠「有没有 admin membership」反推，而这条路径对用户是不可见的。

TLS 那边则是**形态问题**：本仓是「nginx 对外 + 后端内网明文」，
但 nginx 配置里只有 `listen 80`，`docker-compose.yml` 也只暴露明文端口。

## 3. 方案

### 3.1 首启向导（后端）

| 方法 | 路径 | 鉴权 |
| --- | --- | --- |
| GET | `/api/v1/setup/status` | **免认证** |
| POST | `/api/v1/setup/admin` | **免认证**，但**仅当未初始化时可调用** |

- **「已初始化」的判据**：存在 admin Membership
  ——与 `services/identity/password_auth.py` 里 bootstrap 的判定保持一致；
- `POST /setup/admin` 设完初始管理员**直接返回一个会话**（`sess_...`），
  人不用再登录一次；
- 弱密码（<8 位）被拒（与 `password_auth.set_password` 同一套校验）；
- 成功写审计 `setup.admin_created`；
- **`bootstrap_password_is_default`** 如实告诉前端「你现在用的还是默认口令」。

打开登录页时，向导检查目标服务器的初始化状态。启用认证、尚未初始化且没有配置引导口令时，
页面显示管理员用户名、密码和确认密码。创建成功后使用返回的会话直接进入工作区。
如果另一个窗口已先完成初始化，页面返回登录表单。远程 HTTP 连接会提示管理员切换到 HTTPS。
已初始化、配置引导口令或服务端版本不提供状态接口时，保留正常登录入口。

同一数据库下的首启提交会在检查管理员成员关系之前锁定默认租户，
避免多个窗口或进程同时通过初始化检查。

### 3.2 ⚠️ 免认证端点的边界

`POST /setup/admin` 不走 `get_principal`——它必须能在「还没有任何凭据」时调用。
这意味着一旦判定松了就是**未授权提权**。所以：

- 端点**仅当未初始化时可调用**，已初始化 → **409**；
- 本 router **不挂** `dependencies=[Depends(get_principal)]`
  （有些 router 是 router 级挂依赖的，新 router 别复制那个模式）；
- `backend/tests/identity/test_auth.py` 的 `public` 集合里显式列了这两个路径——
  「免认证」必须是**显式登记**的事，不是默认就没人管。

### 3.3 出厂不再带默认口令

`BOOTSTRAP_ADMIN_PASSWORD` 的默认值从 `admin` 改成**留空**：
留空 = 不建引导账号 → 进台走向导或日志里的 bootstrap key。

⚠️ 这是**行为变更**：照抄旧 `.env.example` 的部署里仍写着 `admin`，行为不变；
新部署不再有公开的默认口令。

#### 3.3.1 从挂载文件读口令（`BOOTSTRAP_ADMIN_PASSWORD_FILE`）

容器与 Helm 的标准做法是**挂一个文件**，而不是把口令塞进环境变量——
环境变量会进 `docker inspect`、会被子进程继承、会出现在崩溃转储与日志里。

- 两个来源**二选一**；同时配置视为配置错误，**启动直接失败**（不猜哪个是本意）；
- 文件内容就是口令，只去掉末尾换行（`echo pw > f` 的形态），其余字符原样保留——
  口令里的空格是口令的一部分；
- 文件读不到 / 不是 UTF-8 / 去空白后为空 → **启动失败**。
  静默回落成「没配 = 不建号」会让一次部署看起来成功、实际进不去台；
- 实现在 `backend/app/core/secret_files.py`，启动建号（`ensure_bootstrap_admin`）
  与 `GET /setup/status` 共用同一份解析，所以配置错误在建号那一刻就暴露。

`docker compose` 形态：

```yaml
services:
  backend:
    environment:
      BOOTSTRAP_ADMIN_PASSWORD_FILE: /run/secrets/admin_password
    secrets: [admin_password]

secrets:
  admin_password:
    file: ./secrets/admin_password.txt
```

测试：`backend/tests/identity/test_bootstrap_password_file.py`。

### 3.4 TLS：反代方案（与仓库形态一致）

形态是「nginx 对外做 TLS + 后端内网明文」。
**不做两套**——uvicorn 原生也支持 `--ssl-keyfile`，但那是另一条路。

- `frontend/nginx-tls.conf`：**可选**的 TLS 配置（443 + 证书 + HSTS 等安全头，
  80 只做 301 跳转，`/health` 保留明文给健康检查）；
- `docker-compose.tls.yml`：**可选**的叠加层，把证书与 TLS 配置挂进去并发布 443；
- 默认的 `frontend/nginx.conf` 与 `docker-compose.yml` **不变**——
  没有证书也能 `docker compose up`，这是「开箱即用」的底线。

后端已经会收到 `X-Forwarded-Proto`（反代传了），但**后端目前不解析它**——
按 https 决策（比如 cookie 的 `Secure` 标记）需要时再接
`ProxyHeadersMiddleware`。

## 4. 边界

- **TLS 真握手测不了**：仓库没有证书，也不该把私钥放进仓库。
  这里只保证「配置项被正确读取/装配」；
- **`/health` 在 80 上保留明文**：负载均衡与容器健康检查走明文，
  只跳转会打断它们；
- **向导不覆盖已有账号**：账号已存在时只补超管标记与 admin membership，
  **不覆盖已有密码**；
- **不接管 bootstrap admin key**：那把 key 仍然生成并打印到日志一次
  （`docs/security.md` 已提示「日志因此包含一个有效凭据」）。
  把 key 改成「只在 setup 页面显示一次」需要先解决「key 存哪」，
  本轮不做。

## 5. 明确不做

- **不做 uvicorn 原生 TLS**：形态是反代，两套别都做；
- **不做 Let's Encrypt 自动签发**：证书由运维准备好挂进来；
- **不做多租户的独立初始化状态**：初始化状态是**平台级**的
  （有没有平台超管），不是租户级的；
- **不做「向导里同时创建第一个租户」**：默认租户已由
  `services/identity/tenants.py` 的 bootstrap 建好；
- **不改写已有的 bootstrap admin key 机制**：本轮只是**多**了一条路。
