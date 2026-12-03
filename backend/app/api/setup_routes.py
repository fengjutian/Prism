"""首启向导：把「第一次启动怎么进台」变成一条可走的路。

## 现状的问题

平台此前只有「bootstrap admin key」这一条路：`main.py` 启动时生成一把
`oak_...` 密钥**打印到日志**里。日志会进采集系统、会进备份、会被翻——
凭据躺在日志里不是好设计。

另一条路是 `BOOTSTRAP_ADMIN_PASSWORD`，但它**默认是 `admin`**——
平台出厂就带着一个公开的默认口令。

## 这两个端点解决什么

- `GET /setup/status`：告诉前端「系统初始化了没有」「当前口令是不是默认的」，
  **免认证**（否则没登录就没法知道该不该进向导）；
- `POST /setup/admin`：把初始管理员的账号密码**当场设掉**，返回一个会话，
  让人直接登进去。**只在未初始化时可调用**。

## ⚠️ 免认证端点的边界

`POST /setup/admin` 不走 `get_principal`——它必须能在「还没有任何凭据」时调用。
这意味着一旦它在校验上松了，就是**未授权提权**。所以：

- 端点**仅当未初始化时可调用**，已初始化 → **409**；
- 本 router **不挂** `dependencies=[Depends(get_principal)]`
  （有些 router 是 router 级挂依赖的，新 router 别复制那个模式）；
- 弱密码被拒（≥8 位，与 `services/password_auth.py` 同一套校验）；
- 成功也要**写审计**：谁在什么时候把初始管理员设成了谁。

「已初始化」的判据：**存在 admin Membership**——
与 `services/password_auth.py` 里 bootstrap 的判定保持一致。
