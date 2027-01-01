# Prism 桌面客户端（Tauri）

<!-- acceptance: desktop-installer status: implemented_pending_env -->
验收状态：**尚未完成完整安装包验证**（[验收证据](../../acceptance/evidence/desktop-installer.md)）

本文说明当前桌面客户端的运行方式、前后端关系，以及尚未完成的
Sidecar（内置后端）方案。**当前正式可用的是开发模式和“连接远程服务端”
模式；Sidecar 是实验性半成品，不应作为发布路径。**

## 1. 组成

| 层 | 技术 | 作用 |
| --- | --- | --- |
| 桌面壳 | Tauri 2 / Rust | 原生窗口、标题栏、窗口控制、进程管理 |
| 界面 | React 19 + TypeScript + Vite | Prism 工作区 |
| 后端 | Python 3.12 + FastAPI | Agent Core、数据库、技能、知识库、运行审计 |
| UI 组件 | Base UI | 对话框、下拉选择等无样式 primitives |
| 图标 | Lucide | 所有导航和操作图标 |

桌面界面没有另起一套设计系统；它复用原有 Web 工作区，在应用外壳上增加：

- 自绘标题栏、最小化/最大化/关闭按钮；
- `Ctrl/⌘ K` 命令面板；
- 服务器连接状态和服务器地址切换；
- 桌面版登录页；
- 设置页中的运行时、版本、快捷键和服务器信息。

## 2. 开发模式（推荐，已验证）

```powershell
cd frontend
npm run desktop:dev
```

这一条命令会同时启动：

1. **Agent Core**：`http://localhost:8000`
   - 复用 `scripts/dev.ps1 --backend-only`；
   - 自动选择 Python 3.12+、创建/复用 `backend/.venv`、安装依赖；
2. **Vite**：`http://localhost:5173`；
3. **Tauri 窗口**。

关闭窗口时，`frontend/scripts/desktop-dev.mjs` 会结束整个进程树：
Agent Core、Vite 都会一起退出。Windows 使用 `taskkill /T /F`，POSIX
使用进程组 `SIGTERM`。

开发模式的前端 API 地址由启动脚本注入为：

```text
http://127.0.0.1:8000/api/v1
```

### 端口冲突

- 8000 被占用时，启动日志会报冲突；已有后端可继续使用，客户端会连它。
- 换后端端口：

```powershell
$env:OAOS_DESKTOP_BACKEND_PORT = "8011"
$env:OAOS_DESKTOP_API_BASE = "http://127.0.0.1:8011/api/v1"
npm run desktop:dev
```

- 5173 是 Tauri `devUrl` 固定地址，不建议改动。

### 普通浏览器开发

```powershell
cd frontend
npm run dev
```

浏览器模式使用同源 `/api/v1`，由 Vite/nginx 反向代理到后端；需要另外启动
Agent Core。

## 3. 打包与“连接远程服务端”模式

```powershell
cd frontend
npm run desktop:check   # 编译 Rust/WebView，不生成安装包
npm run desktop:build   # 生成 NSIS 安装包
```

推荐企业部署方式：

```text
Tauri 客户端  ──HTTPS──>  已部署的 Agent Core
```

在登录页底部、标题栏服务器按钮或 **设置 → 服务器连接** 中填写服务地址。
支持服务根地址或完整 API 基地址；保存后会清理当前会话并重新连接。

远程后端必须允许桌面来源，例如：

```dotenv
CORS_ORIGINS=https://agents.example.com,http://tauri.localhost,https://tauri.localhost,tauri://localhost
```

当前后端默认已包含 Tauri 的 Windows/macOS/Linux 来源。OIDC 登录还要求
IdP 接受该部署的桌面回调地址；账号密码登录不受影响。

### 3.1 设置页与“连不上”的判断顺序

设置页（`/settings`）是「左侧目录 + 右侧内容」：目录常驻，只有选中分区的内容会被渲染，
没有参数时落在默认分区「连接」。URL 可直达某一分区（`?section=`，旧的 `?tab=` 仍然兼容）：

| 目录 | `?section=` | 内容 |
| --- | --- | --- |
| 连接 | `connection`（默认） | 服务端地址、运行环境、重新检测 / 更改服务器 |
| 外观 | `appearance` | 语言与主题（服务端持久化） |
| 快捷键 | `shortcuts` | 桌面工作区里的键盘操作 |
| 关于 | `about` | 客户端版本与构建信息 |

客户端把“连不上”拆成三种可区分的状态，避免一句“请确认后端已启动”把人带偏：

1. **`/health` 不通** —— 进程没起或端口不对；
2. **`/health` 通、接口请求却拿不到响应** —— 来源被 CORS 拦下，或反向代理不放行 `OPTIONS` 预检；
   提示会给出当前页面来源，让你把它加进 `CORS_ORIGINS`；
3. **接口返回 HTTP 错误** —— 业务错误，按服务端的错误信封展示（带 `request_id`）。

接口请求只在**有请求体**时才带 `Content-Type`：无体的 GET 保持“简单请求”，
不会为一次读操作额外触发预检。`scripts/dev.py` 注入的 `CORS_ORIGINS` 也保留了
Tauri 来源，打包客户端连开发后端时不会出现“健康检查通过、接口全被拦”。
服务端从离线恢复到在线时，壳会重试 `/me` 与工作区加载，并清掉仍挂着的传输层报错。

页面宽度跟着窗口走：内容封顶 1120px；≤900px 时地址与操作换成上下两行；
≤760px 时左侧目录收成顶部一排入口；≤640px 时信息栅格收成单列。
外壳的折叠断点与 `Grid.useBreakpoint` 的 lg（992）对齐，
避免“侧栏还渲染、CSS 已经竖排”把主区顶出屏幕。


## 4. Sidecar（内置后端，待安装包验收）

### 4.1 Sidecar 是什么

Sidecar 直译是摩托车挎斗，在桌面软件中指“主程序旁边挂着的独立进程”。
这里指：

- 把 Python/FastAPI 后端用 PyInstaller 打成一个独立 exe；
- Tauri 启动时自动启动它，退出时结束它；
- 用户不需要安装 Python，也不需要开终端跑 uvicorn。

适合单机、离线、开箱即用的交付；不适合要求统一升级、集中审计的企业部署。

### 4.2 当前已有的文件

| 文件 | 状态 | 说明 |
| --- | --- | --- |
| `backend/desktop_server.py` | 已写 | 冻结后端的启动入口，支持数据目录、端口、首次迁移 |
| `backend/scripts/build_sidecar.py` | 已写 | PyInstaller 打包脚本，输出 Tauri externalBin |
| `backend/requirements/desktop.txt` | 已写 | 打包依赖（PyInstaller） |
| `frontend/src-tauri/src/lib.rs` | 已接入 | release 模式启动 sidecar，并在退出时通过标准输入通知后端 |
| `frontend/src-tauri/tauri.conf.json` | 部分完成 | 增加了 `externalBin` 配置，**尚未完成完整安装包验证** |
| `frontend/src/client/config.ts` | 部分完成 | 打包默认地址改为 `http://127.0.0.1:18765/api/v1`，开发脚本覆盖为 8000 |
| `frontend/src-tauri/binaries/` | 产物 | 生成的 sidecar exe，不应作为源码提交 |

### 4.3 设计约定（已写入代码）

- sidecar 只监听 `127.0.0.1:18765`，不暴露到局域网；
- 数据目录由 Tauri 的 `app_data_dir()` 决定，例如 Windows：
  `%APPDATA%\com.openagentos.desktop`；
- 数据库固定为数据目录下的 `agent_platform.db`；
- 产物目录为数据目录下的 `artifacts/`；
- 模型目录为数据目录下的 `model-catalog/catalog.sqlite3`；
- 首次启动由 Alembic 自动建表；
- 新安装在登录页创建首个管理员，沿用服务端的密码校验；
- Rust 退出时关闭 sidecar 的标准输入，后端收到 EOF 后正常停止；
- 后端日志写入应用数据目录的 `backend.log`；
- SQLite 存在待迁移版本时，先在主数据库所在目录生成
  `backups/database/agent_platform.before-<目标修订>.sqlite3`，再执行迁移。
  旧版备份可原名移入此目录，同名文件请分别保留。恢复须关闭客户端及后端，保留当前数据库后再用备份替换。

### 4.4 构建步骤

```powershell
cd backend
.\.venv\Scripts\python.exe -m pip install -r requirements/desktop.txt
.\.venv\Scripts\python.exe scripts\build_sidecar.py
```

脚本会检查 OCR 依赖，用冻结后的可执行文件渲染 PDF 并断言识别结果，
再按 `rustc -vV` 的 host triple 把 onefile 产物复制为：

```text
frontend/src-tauri/binaries/agent-platform-backend-x86_64-pc-windows-msvc.exe
```

然后执行 `npm run desktop:build`。安装包通过 Tauri `externalBin` 携带它。

### 4.5 已知问题

- **安装包验收**：仍需在干净 Windows 环境验证安装、升级、卸载和关闭窗口后的进程清理。
- **OCR**：构建脚本会检查 RapidOCR、ONNX Runtime 和 PyMuPDF，并用打包产物执行 PDF OCR 冒烟检查。
- **独立 sidecar 首次启动失败已定位但未完成复验**：初始版本在导入
  `app.main` 后才 `chdir`，导致迁移库和运行库可能指向不同 SQLite 文件；
  `desktop_server.py` 已改为在导入前准备数据目录，但修复版构建被中止，
  尚未复测。
- **体积与启动时间**：包含 OCR 的 Windows x64 onefile 实测约 227 MiB，
  每次启动会先解包到临时目录。
- **升级与恢复**：sidecar 与客户端版本绑定。升级前保存 SQLite 快照，失败后可手工恢复。
  自动回滚仍待实现。

### 4.6 结论

在完成以下事项前，不要把 Sidecar 接进正式安装包：

1. 重新编译 Rust 并验证 sidecar 能启动、健康检查通过、窗口关闭后进程退出；
2. 验证 OCR、技能市场、知识库、文件上传等依赖数据/外部程序的功能；
3. 在新安装上通过客户端创建管理员并验证重启后可登录；
4. 使用旧版本数据验证迁移前备份和恢复；
5. 在干净 Windows 机器上做安装、卸载、升级测试。

在此之前，交付方式应保持为：**开发模式一条命令启动前后端；正式安装包连接
已部署的 Agent Core**。

## 5. 目录索引

```text
frontend/
  scripts/desktop-dev.mjs       开发模式前后端编排
  src-tauri/
    binaries/                   sidecar 构建产物（实验性）
    src/lib.rs                  Tauri 入口、sidecar 生命周期
    tauri.conf.json             窗口、devUrl、externalBin、安装包
  src/client/config.ts          运行时服务地址
  src/desktop/                  标题栏、命令面板、窗口控制、健康检查
  src/features/client/          服务器连接对话框
  src/pages/DesktopLoginPage.tsx
backend/
  desktop_server.py             冻结后端启动入口（实验性）
  scripts/build_sidecar.py      PyInstaller 构建脚本（实验性）
  requirements/desktop.txt      打包依赖
docs/features/client/desktop-client.md 本文
```
