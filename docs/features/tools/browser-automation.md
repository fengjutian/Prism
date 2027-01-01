# 浏览器自动化：装 octop-browser 这个库，不搬 Octop 的胶水

<!-- acceptance: browser-p3 status: in_progress -->
验收状态：**Chrome 挂代理做出口管控待做**（[验收证据](../../acceptance/evidence/browser-p3.md)）

页面跳转后可调用 `browser.wait_for_stable`，传入目标元素的 CSS 选择器。工具检查文档、
字体和视口内图片的加载状态，并采样正文前 150 个元素和目标元素的布局。采样连续稳定
至少 300 毫秒后才返回成功。跳转导致执行上下文被销毁时，会在原超时期限内重新采样。
对列表末尾等采样范围外的内容，建议明确指定目标元素。

> 状态：**P0 / P1 / P2 已实现，P3 部分**（默认关闭：需 `BROWSER_ENABLED=true` + allow 规则）；
> `eval_js` 已做成双开关 + 强制审批；支持会话内录制回放和本地 Chrome 代理出口。

在实时预览启用交互后，点击「开始录制」，操作完成后停止。最多保存 100 次成功的点击、滚动和控制键操作。文字输入会停止录制，需重新输入。回放会真实执行操作，请先恢复初始画面。每步比对截图版本，约 3 秒内无法匹配则中止。退出交互会清空记录。

在后端配置 BROWSER_PROXY_SERVER=http://proxy.example:3128 后重启。支持 HTTP、HTTPS 和 SOCKS5 地址，须含端口，不接受内嵌凭据或远程 CDP。代理仅用于本地 Chrome 的代理流量，Chrome 本地地址绕行规则仍然适用。
> 对标：[octop-browser](https://github.com/TencentCloud/octop-browser) v1.0.1（TencentCloud，MIT）
> 同构先例：[git-integration.md](git-integration.md)（默认关闭的 builtin 工具集）、
> [memory-library.md](../knowledge/memory-library.md)（整包 vendor，**本文件不走这条路**，理由见 §4）
> 盘点基线：[octop-feature-inventory.md](../planning/octop-feature-inventory.md) 的「浏览器环境 `infra/browser` ❌」

## 0. 结论

**能搬，但不搬代码，搬依赖。**

把 `octop-browser==1.0.1` 当第三方库装进 backend，自己写大约 400 行适配层
（工具规格 + 会话租约 + 截图落产物 + 策略放行）。三条理由：

1. 它是**纯 Python 的 MIT 库**（139 KB wheel、4 个依赖、45 个文件 1.07 万行），核心逻辑不需要本地补丁；
2. 上游**很活跃**（1.0.1 于 2026-12-01 发布），vendor 一份副本等于给自己排一个每版必做的 diff 任务；
3. Octop 侧的参考实现（`api/routers/browser/` 6 个文件 1262 行）**全是胶水**，绑死 `octop.api.deps`、
   `octop.infra.control.browser.*`、`OctopServer` 注入，直接搬过来得到的是编不过的代码，不是能力。

所以：**库用上游的，接线自己写。**

## 1. 问题：我们这个仓库没有浏览器能力

现在的「浏览器」只有三处，都不是给 Agent 用的：

| 位置 | 是什么 | 能不能给 Agent 用 |
|---|---|---|
| `frontend/e2e/smoke.py` | Playwright 驱动的 UI 冒烟测试 | 不能，测试专用 |
| `backend/tests/identity/test_cookie_session.py:34` 的 `browser` 夹具 | 摘掉 Authorization 头的 httpx 测试客户端（模拟浏览器，**不是浏览器**） | 不能 |
| `backend/app/agent_templates/library/**` 里的 Playwright 字样 | Agent 提示词文案 | 不能，只是文字 |

结果是：Agent 能读文件、跑隔离执行器、调 MCP，但**打不开一个网页**。
「去这个网站查一下价格 / 帮我把这张表填进后台」这类任务，目前只能靠执行器里的 `curl`
或让用户自己截图，且拿不到登录态、点不准元素。

## 2. 根因：这三件事不在一个层级

把「浏览器自动化」拆开，责任边界很清楚：

```text
CDP 驱动 / DOM 快照 / ref 定位 / 动作集   ← octop-browser（库）
会话与 profile 生命周期 / 空闲回收 / 多租户隔离 ← 宿主（我们）
HTTP 路由 / 截图回灌 / 策略与审批          ← 宿主（我们，薄）
```

`octop-browser` 只做第一层，而且做得比较彻底：起 `--remote-debugging-port` 的 Chromium、
自己讲 CDP（不用 Playwright）、元素 ref 来自活 DOM、profile 落盘保住登录态。
第二、三层的参考实现长在 Octop 里，但它们和 Octop 的用户体系、错误码、工作区、
SSE 投屏、控制权移交绑在一起——那部分**不是可复制的模块，是可参考的形状**。

这也是为什么搬运成本和 `octop-memory` 完全不同：记忆库的搬运边界是「整包换名字」，
浏览器库的搬运边界是「装依赖 + 写 400 行宿主」。

## 3. 事实核验（都是实测，不是引用 README）

本地 `Octop/` 参考副本里**没有** `infra/browser` 源码（只有 `infra/control/browser/setup.py`
这种「准备 profile、解析 display」的宿主胶水），`Octop/pyproject.toml:44` 只是一行
`"octop-browser>=1.0.1"` 的依赖声明——也就是说，**「直接移过来」这个动作在本地无源可移**，
必须从 PyPI/GitHub 取。取到之后核对到的事实：

| 项 | 值 |
|---|---|
| 发行名 /版本 | `octop-browser` / `1.0.1`（2026-12-01） |
| 许可证 | MIT（`License-Expression: MIT`，wheel 内含 LICENSE） |
| Python | `>=3.11`（我们镜像 3.12，本地开发 3.11.9，都满足） |
| 体积 | wheel 139,445 B；解包 45 个 `.py`、10,760 行 |
| 运行时依赖 | `aiohttp>=3.9`、`mcp<3,>=1.9`、`pydantic>=2.0`、`websockets>=12.0` |
| 包布局 | `cdp/`（客户端、启动器、对话框、settle）、`dom/`（builder、refs、vom）、`actions/`、`session.py`、`profile.py`、`install.py`、`idle.py`、`record/`、`mcp_server.py`、`cli.py` |
| 动作集 | 28 个：`navigate` `dom_tree` `observe` `batch` `settle` `debug_snapshot` `screenshot` `click` `type` `fill` `press` `wait` `select` `scroll` `hover` `eval_js` `go_back` `go_forward` `reload` `new_tab` `switch_tab` `close_tab` `list_tabs` `close_session` 等 |
| 公开 API | `BrowserSession.create(profile=…, settings=…, mode=…)`、`browser_tool(action=…)`、`ToolResult` |
| 私有但被 Octop 用了 | `octop_browser.tool_interface._registry`（模块级 `dict[profile, BrowserSession]`）——**我们不要碰** |
| 截图返回 | `ToolResult.content` 是**文件路径**，可选 base64 放 `metadata` |
| 配置面 | `OctopSettings`（`profiles_dir` / `screenshots_dir` / `chrome_bin` / `cdp_ws_url` / `idle_timeout_minutes` / viewport / mode），环境变量前缀 `BROWSER_USE_*` |

顺带一个中文文档里没写、但源码里有的点：`screenshot` 落盘到 `screenshots_dir`，
所以**截图天然就是文件**，不需要我们再转一次 base64。

## 4. 三条路线，选 B

| | A. 整包 vendor（照 `packages/memory/`） | **B. 装依赖 + 薄适配（选它）** | C. 当 MCP 服务器接进来 |
|---|---|---|---|
| 代码量 | 1 万行进仓库 | ~400 行 | **0 行** |
| 升级方式 | 每版手工 re-vendor + diff | 改 `requirements.txt` 一行 | 改镜像里装的版本 |
| 截图给视觉模型 | 可以 | 可以（写进产物再回灌） | **不行**：`mcp_client.py:118` 的 `text` 只取 `type=="text"`，图片内容被丢掉 |
| 租户 profile 隔离 | 可以 | 可以 | 难：MCP 进程全局一份 `BROWSER_USE_PROFILES_DIR`，按 Agent 分目录要起 N 个进程 |
| 生命周期控制 | 可以 | 可以（自己持租约） | 受 `mcp_idle_seconds` 支配，Chrome 与 MCP 子进程寿命不一致 |
| 许可义务 | 必须保留 NOTICE + 文件头 | 依赖声明里注明来源即可 | 同 B |
| 风险 | 同步成本高、上游改动要手工合并 | 上游 API 漂移（用公共 API 可缓解） | 能力被阉割（无图片回灌） |

**选 B。** 理由不是「B 最好」，而是 **A 的收益（可改源码）我们不需要、C 的收益（零代码）被
`mcp_client` 只认文本这条限制吃掉**。C 保留为降级方案：如果只是想先验证「模型会不会用浏览器」，
把 `python -m octop_browser.mcp_server` 注册成一个 MCP 服务器就能试，一行代码不用写。

## 5. 落点（P0 / P1 已全部落地）

| 文件 | 动作 | 状态 |
|---|---|---|
| `backend/requirements.txt` | 固定 `octop-browser==1.0.1`（不写 `>=`） | ✅ |
| `backend/app/core/config.py` | `browser_enabled` / `browser_chrome_bin` / `browser_profiles_dir` / `browser_headless` / `browser_idle_timeout_minutes` / `browser_allowed_hosts` / `browser_max_sessions`，写法照 `git_repository_roots`（`config.py:432`） | ✅ |
| `backend/app/services/browser/profiles.py` | profile 名 `t-<租户>-a-<Agent>` 派生 + 目录（不用 `~/.octop-browser`） | ✅ |
| `backend/app/services/browser/sessions.py` | 租约表 + CDP 探活 + 后台空闲回收 + 会话上限 + 按 profile 关会话 | ✅ |
| `backend/app/services/browser/tools.py` | 14 个工具的规格（+ `eval_js` 共 15 个）+ `ensure_browser_tools` + async `run_browser_tool` + 跳转守卫，写法照 `git_tools.py:208` | ✅ |
| `backend/app/services/tooling/core/executor.py` | `BUILTIN_ASYNC_IMPLEMENTATIONS` + `_execute_builtin` 的异步分支（见 §6.1） | ✅ |
| `backend/app/services/skills_catalog/builtin_skills.py` | 播种链里调 `ensure_browser_tools`，与 git 工具同一处 | ✅ |
| `backend/app/services/artifacts/service.py` | 截图登记成 `ToolArtifact` | 复用，未改 |
| `backend/app/api/v1/tools/browser.py` | `GET /browser/sessions`、`DELETE /browser/sessions/{profile}`（跨租户 404、写操作审计） | ✅ |
| `frontend/src/features/browser/BrowserSessionsPanel.tsx` | 会话面板：5 秒轮询、断开、最近动作/页面/截图 | ✅ |
| `backend/tests/tooling/test_browser_tools.py` | 40 个用例：规格/注册/隔离/策略/参数闸/开关/异步分派/回收/上限/写操作标记/跳转守卫/并发串行/历史导航/eval_js 双开关 | ✅ |
| `backend/tests/tooling/test_browser_api.py` | 10 个用例：列表、租户隔离、开关关闭、断开、跨租户 404、快照排序 | ✅ |

不做新的 `execution_type`。浏览器工具就是 `execution_type="builtin"`——它走的是同一套
「注册 → schema → 策略 → 审批 → 审计 → 执行」链路，只是实现是 async 的。

## 6. 四个真正的坑

### 6.1 builtin 原本只支持同步实现（已解决）

`tool_executor.py:55` 把 `BuiltinImplementation` 定义成 `Callable[[dict], dict]`，
`:143` 用 `asyncio.to_thread(implementation, …)` 跑。而 `browser_tool` / `BrowserSession.*`
**全是 async**，且必须活在**同一个事件循环**里才有意义（CDP WebSocket 连接不能跨循环复用）。

两种写法：在 `_execute_builtin` 里加一条「先查 async 注册表、命中就 `await`」的分支；
或者给工具加 `execution_type="browser"` 走全新分支。**选了前者**，因为后者要在
`policy.py` 的 `verified_builtin`（`:66`）、`tool_offload`、审计文案、前端工具页各开一个洞，
而 async builtin 的改动只落在执行器一处：

```python
BUILTIN_ASYNC_IMPLEMENTATIONS: dict[str, AsyncBuiltinImplementation] = dict.fromkeys(
    BROWSER_TOOL_NAMES, run_browser_tool
)

async def _execute_builtin(tool, arguments, *, directory_grant_key, artifact_store=None, …):
    async_impl = BUILTIN_ASYNC_IMPLEMENTATIONS.get(tool.name)
    if async_impl is not None:
        return await asyncio.wait_for(
            async_impl(tool.name, arguments, artifact_store=…, invocation_id=…, run_id=…, agent_id=…),
            timeout=tool.timeout_seconds,
        )
    implementation = BUILTIN_IMPLEMENTATIONS.get(tool.name)
    …
```

异步实现的统一签名是 `(tool_name, arguments, *, artifact_store, invocation_id, run_id, agent_id)`：
浏览器要登记截图产物，就必须拿到运行上下文，而同步内建实现（echo / 本地目录）不需要。

注意超时语义会变：现在是「线程里的同步函数被 `wait_for` 掐掉」，浏览器是
「协程被取消」——Chrome 进程不会因为协程取消而退出，所以**取消后必须显式
`session.close()` 或交给空闲回收**，否则每次超时都漏一个 Chrome。

### 6.2 策略是 deny-by-default，浏览器工具默认谁也调不到

这是设计上想要的，但文档要写死，免得联调时以为是坏了：

1. 新注册的 `browser.*` 不在 `DEFAULT_ALLOWED_TOOLS`（`tool_offload.py:37` 只有 `artifact.read`），
   所以 `policy.py:108` 那条「平台内建只读工具默认放行」**不适用**；
2. 开启目录隔离的 Agent 可以显式授权常规浏览器操作，包括前进、后退、刷新和表单交互。
   `browser.eval_js` 仍受目录隔离门控。

上述工具仍需要显式的允许策略。`browser.click` 和 `browser.fill` 可以改变网站状态，仍按写操作处理。
本地项目文件由目录工具按原有授权路径读写。

### 6.3 profile 就是凭据，隔离必须在宿主层做

Chrome 的 user-data-dir 里躺着 cookie、localStorage、已登录会话。上游的 profile 只是
**一个字符串名字**，`BrowserSession.create(profile="work")` 不会替你校验这个 `work` 属于谁。
Octop 是在宿主层用 `user-<id>` 前缀硬编码保证的（`Octop/src/octop/infra/utils/browser_media.py:41`
的 `return f"user-{user_id}"`，路由层直接调它），我们没有那层，所以：

- profile 名由宿主派生，**不接受模型传任意字符串**（否则一个 Agent 能 `profile="tenant-b"` 读别人的登录态）；
- `profiles_dir` 按租户分目录，不用全局 `~/.octop-browser`；
- 工具 schema 里不暴露 `profile` 字段，只暴露业务参数。

### 6.4 截图不登记成产物，就等于没截

`workspace_image.py:138` 的 `collect_workspace_images` 只从**已登记的 `ToolArtifact`** 里取图片
（还要求租户可读 + 路径包含性校验）。上游 `screenshot` 返回的是路径，所以适配层必须：

1. 把 PNG 写到当前 Agent 工作区（`inbound/` 或产物目录）；
2. `ArtifactStore` 登记；
3. 工具结果里返回产物 id + 路径文本。

不做这一步，模型看到的是一个它读不到的文件路径，视觉回灌和产物中心都不会出现这张图。

## 7. 配置（宿主侧）

| 变量 | 默认 | 说明 |
|---|---|---|
| `BROWSER_ENABLED` | `false` | 总开关；关闭时 `ensure_browser_tools` 不注册任何工具（同 `git_enabled()`），**执行期还会再查一次**，所以改回 `false` 立即失效 |
| `BROWSER_CHROME_BIN` | 空 | 空则交给上游自动探测；容器里建议显式指向系统 Chromium |
| `BROWSER_PROFILES_DIR` | `DATA_DIR/browser/profiles` | 按租户再分一层子目录 |
| `BROWSER_HEADLESS` | `true` | 服务端默认无头；`auto` 交上游判 `DISPLAY` |
| `BROWSER_IDLE_TIMEOUT_MINUTES` | `10` | 上游默认 `0`（不回收），我们**不能沿用**——服务端会攒 Chrome |
| `BROWSER_ALLOWED_HOSTS` | 空 | 空 = 不限制（仅开发）；非空时在 `navigate` 前做域名白名单，见 §11.3 |
| `BROWSER_MAX_SESSIONS` | `4` | 进程内并行会话上限，超了排队 |
| `BROWSER_EVAL_JS_ENABLED` | `false` | `browser.eval_js` 的第二个开关；打开后该工具仍带 `requires_approval=True`，每次调用都要人批 |

## 8. 不做什么

1. **不搬 Octop 的 6 个 router 文件**（`env.py` / `harness.py` / `record_replay.py` / `stream.py`
   / `uninstall.py` / `__init__.py`，1262 行）。它们绑 `octop.api.deps`、`octop.infra.errors`、
   `octop.infra.control.browser.bundled`、`octop.api.common.agent_workspace`，搬过来要么改名改到
   面目全非，要么把 Octop 的 `infra/` 一起搬进来。
2. **不做 SSE 投屏与控制权移交**（`stream.py` 那套 screencast + `_CONTROL_OWNERS`）。
   我们的产品形态是后端 + 前端 REST，没有「人接管浏览器」的场景；要做也是 P3 的独立设计。
3. **不做 record / replay 的守护进程**（`octop_browser.record.daemon`）。
   它是单例长驻进程 + 固定端口，和「单容器单 worker」的部署（`backend/Dockerfile` 的 CMD 无
   `--workers`）勉强能共存，但多实例部署会直接撞车。等真有录制需求再评估。
4. **不复用 `~/.octop-browser/`**：那是上游 CLI 的单机默认路径，和我们的多租户模型冲突。
5. **不把 Chromium 打进 pip 依赖链**：二进制 ~150 MB，`install-browser` 走的是下载而不是 wheel。
   镜像里装系统 Chromium，或挂一个 volume 预热。
6. **`eval_js` 默认不给，给了要人批**：它是唯一能在页面里任意执行 JS 的工具
   （能读到 `localStorage` 里的令牌；HttpOnly cookie 读不到）。所以它要**两个开关**
   （`BROWSER_ENABLED` + `BROWSER_EVAL_JS_ENABLED`），注册时 `requires_approval=True`，
   每次调用走人工审批；表达式长度上限 4000 字符。

## 9. 验收

| 期 | 验收（可执行） |
|---|---|
| **M0** 依赖可用 | `pip install octop-browser==1.0.1` 后 `python -c "import octop_browser"` 在本地 3.11 与 3.12 镜像里都过；`BrowserSession.create()` 能起 Chrome、`screenshot` 落出 PNG |
| **M1** 工具可用 | `BROWSER_ENABLED=true` + 一条 allow 规则后：`browser.navigate` 打开页面、`browser.dom_tree` 返回带 ref 的元素、`browser.screenshot` 产出 `ToolArtifact` 并出现在产物中心；**没有规则时 403**（`POLICY_DENIED`） |
| **M2** 隔离 | 两个租户各自 `navigate` 到需要登录的站点，profile 目录不重叠、cookie 不串；模型传不了 `profile`（schema 里没有该字段） |
| **M3** 生命周期 | `BROWSER_IDLE_TIMEOUT_MINUTES=1` 后静置 90 秒，`ps` 里该 profile 的 Chrome 进程归零；并发 5 个 `navigate` 时会话数不超过 `BROWSER_MAX_SESSIONS` |
| **M4** 容器 | `docker compose` 里 headless 起得来（`--no-sandbox` 由上游按内核能力自动加），容器内截图正常 |
| **M5** 交互 | 本地静态页：`fill` 输入 → `click` 按钮 → `wait(text=…)` 命中；写操作在 Ask / Plan 模式下不可见；配了白名单时点击跳到站外 → 403 且会话被关 |
| **M6** 会话面板 | `GET /browser/sessions` 只返回本租户的会话；`DELETE` 关掉后列表里消失；跨租户或不存在一律 404；面板每 5 秒自动刷新 |
| **M7** 历史与 `eval_js` | `go_back` / `reload` 在本地两页站点上回退成功；`eval_js` 在只开 `BROWSER_ENABLED` 时 403、两个开关都开才执行，且工具行的 `requires_approval=True` |

M1 之前所有用例都应断言「工具不可见」——`BROWSER_ENABLED=false` 是默认值，注册即不生效。

## 10. 分期

| 期 | 范围 | 依赖 | 状态 |
|---|---|---|---|
| **P0** | 依赖 + `navigate` / `dom_tree` / `screenshot` 三个**只读**工具 + 策略拦截 + 截图落产物 | 无 | ✅ |
| **P1** | 交互工具（`click` / `fill` / `type` / `press` / `select` / `scroll` / `hover` / `wait`）+ 动作后跳转守卫；审批做成**按工具可配**（`requires_approval` / `approval_flow_id`），不逐次审批 | P0 | ✅ |
| **P2** | 会话管理 API（列表 / 断开 / 最近截图状态）+ 前端「运行监控 → 浏览器」面板 | P1 | ✅ |
| **P3** | `eval_js`（双开关 + 强制审批）✅；record / replay、目录隔离 Agent 的接入评估、Chrome 挂代理做出口管控待做 | P2，按需求 | 🚧 部分 |

## 11. 风险

1. **私有符号诱惑**。Octop 自己就在用 `octop_browser.tool_interface._registry`
   （`harness.py:89`）做会话复用与健康检查。我们**只允许用 `BrowserSession.create()` 建自己的租约表**，
   因为 `_registry` 是模块级私有字典，1.0.x 改内部结构就会断。代价是：上游 `browser_tool()` 自己
   也维护一份 `_registry`，两套注册表并存（它按 profile 名去重，我们按 `(tenant, agent)` 去重，
   只要 profile 名唯一就一致——这点要在测试里钉住）。
2. **Chrome 泄漏**。默认 `idle_timeout_minutes=0`（关），服务端会攒进程；且协程超时取消不会杀 Chrome。
   缓解：宿主默认值改成 10 分钟回收 + 停机时 `close_all()` 兜底 + M3 用例断言进程数归零。
   进程被 `kill -9` 时仍会留孤儿 Chrome——那要等外部 watchdog 或容器重启。
3. **SSRF / 内网穿透**。浏览器能访问 `127.0.0.1`、`169.254.169.254`、docker 网段，
   而现有执行器网络白名单（[executor-network-allowlist.md](../execution/executor-network-allowlist.md)）挂在**执行器的出口代理**上，
   浏览器的流量不经过它。缓解：`BROWSER_ALLOWED_HOSTS` 在 `navigate` 前拦截 + 解析后校验 IP 段；
   更强的做法是给 Chrome 挂 `--proxy-server` 走 egress-proxy，但上游 launcher 不暴露这个参数，
   需要 `BROWSER_USE_CDP_WS_URL` 接一个外部受控 Chrome——那是 P3 的事。
4. **单 worker 假设**。会话租约表在进程内存里，`uvicorn --workers N` 会让每个 worker 各起一份 Chrome、
   抢同一个 user-data-dir 锁。当前部署是单 worker（`backend/Dockerfile`）；启动时检测到
   `WEB_CONCURRENCY>1` 会明确告警，但**多实例前必须把租约挪到外部**（Redis 或独立的 browser 服务）。
5. **登录态即凭据**。profile 目录里有可用的 cookie，备份、导出、运维排查都可能把它带出去。
   缓解：目录落在 `DATA_DIR` 下并纳入备份排除清单，文档与 `.gitignore` 明确不采集。
6. **许可与归属**。MIT 允许当依赖用；`requirements.txt` 加注释写明用途，本文记录来源与版本。
   对外文档不能写「自研浏览器自动化」。

## 12. 和 Octop 的对应关系（给人看的对照表）

| Octop 的东西 | 我们的处理 |
|---|---|
| `pyproject.toml:44` 的 `octop-browser>=1.0.1` | 照搬思路，但**固定版本** `==1.0.1` |
| `api/routers/browser/harness.py`（会话解析 + 健康检查） | 重写为 `services/browser/sessions.py`（~150 行），只用公共 API |
| `api/routers/browser/stream.py`（SSE 投屏） | 不做 |
| `api/routers/browser/record_replay.py` | 不做（P3 再评估） |
| `api/routers/browser/env.py`（Chromium 安装进度流） | 不做：镜像里预装 Chromium，不给运行时下载能力 |
| `infra/control/browser/setup.py`（profile 准备、display 解析） | 只在 `profiles.py` 里取「按租户派生目录」这一条 |
| `infra/utils/browser_media.py`（`user_browser_profile`、截图目录） | 重写为 `profiles.py` + 产物登记 |
| `dashboard` 的浏览器面板 | 不做（P2 只做会话列表） |

## 13. 实现记录（P0 / P1 / P2）

### 13.1 落地了什么

| 能力 | 落点 | 行为 |
|---|---|---|
| 依赖 | `backend/requirements.txt` | `octop-browser==1.0.1`，固定版本 |
| 开关 | `BROWSER_ENABLED` | 默认 `false`；关着时 `ensure_browser_tools` 直接返回空，**连工具行都不建**；执行期再查一次，关掉即失效 |
| 只读工具（9 个） | `backend/app/services/browser/tools.py` | `navigate` / `dom_tree` / `screenshot` / `scroll` / `hover` / `wait` / `go_back` / `go_forward` / `reload`，`execution_type=builtin`，`read_only=True`，超时 120s |
| 写操作工具（5 个） | 同上 | `click` / `fill` / `type` / `press` / `select`，`read_only=False`（Ask / Plan 模式自动不可见） |
| `eval_js`（1 个，默认不注册） | 同上 | 需 `BROWSER_ENABLED` + `BROWSER_EVAL_JS_ENABLED` 两个开关；注册时 `requires_approval=True`，每次调用走人工审批；表达式 ≤ 4000 字符 |
| 异步执行 | `backend/app/services/tooling/core/executor.py` | `BUILTIN_ASYNC_IMPLEMENTATIONS`，命中就先走 `await`，不进线程池 |
| 播种 | `builtin_skills.py` 的 `ensure_builtin_capabilities` | 与 git / office 工具同一处；改开关后**要重启**才补建工具行（与 git 一致） |
| 状态隔离 | `backend/app/services/browser/sessions.py` | 每个 profile 至多一个 `BrowserSession`；复用前用 `list_tabs` 探活，失败就丢 |
| 空闲回收 | 同上 | 后台 asyncio 任务每 30s 扫一次，超过 `BROWSER_IDLE_TIMEOUT_MINUTES` 关会话并 `kill=True` |
| 会话上限 | 同上 | 超过 `BROWSER_MAX_SESSIONS` 先关最久未用的那个 |
| 跳转守卫 | `tools.py` 的 `_after_action` | 每次动作成功后复查**所有标签页** URL；越界就关整个会话并 403（JS 跳转 / `target=_blank` / 重定向都拦得住），同时记下 `last_url` / `last_action` |
| 会话面板 API | `backend/app/api/v1/tools/browser.py` | `GET /browser/sessions`（按租户过滤、功能关闭返回空）、`DELETE /browser/sessions/{profile}`（`write:tools`，跨租户 404，写审计 `browser.session.close`） |
| 会话面板 UI | `frontend/src/features/browser/BrowserSessionsPanel.tsx` | 「运行监控 → 浏览器」：5 秒轮询、已运行/空闲时长、最近动作/页面/截图、断开按钮 |
| 动作串行化 | `sessions.py` 的 `action_guard` | 同一 profile 上的动作互斥：同一个 Agent 的 chat 与 cron、或一轮里的并发工具调用不会互相把页面切走 |
| 停机回收 | `main.py` 的 lifespan 收尾 | 停机时 `close_all()` 关会话并杀 Chrome，避免留孤儿进程；`WEB_CONCURRENCY>1` 且开着浏览器时启动告警 |
| 截图产物 | `tools.py` 的 `_persist_screenshot` | 写进存储后端 + 登记 `ToolArtifact`，结果里 `artifacts[*].artifact_id`，形状与执行器产物一致（`agent_runtime._artifact_ids_of` 认它） |
| 登录态隔离 | `backend/app/services/browser/profiles.py` | 名字 `t-<租户>-a-<Agent>`，字符白名单化；目录 `ARTIFACT_DIR/browser/profiles`，**不复用** `~/.octop-browser` |

### 13.2 与设计稿的偏差（都以代码为准）

1. **空闲回收由我们做，上游那套关掉**：`OctopSettings(idle_timeout_minutes=0)`。两套计时器
   同时跑会互相踩（上游只关 Chrome、不关会话，我们的租约表就会留着死连接）。
2. **测试放在 `tests/tooling/`**，不是设计稿里写的 `tests/browser/`：它测的是工具接线，
   跟 tooling 其它用例同目录比新开一层更合理。
3. **SSRF 只做到主机名白名单**（`BROWSER_ALLOWED_HOSTS`，按后缀匹配）+ 拒绝非 http(s)。
   没有做 DNS 解析后的 IP 段校验，解析到 `127.0.0.1` 的公网域名仍能穿过——
   真正的出口管控要靠在 Chrome 前面挂代理（见 §11.3，P3）。
4. **没有运行上下文时不登记产物**：手工调用 / 测试里 `invocation_id`/`run_id` 为空，
   只回 PNG 路径并保留 `artifact_id: null`，不凭空造一个挂在不存在关系上的产物。
5. **写操作不逐次审批**。设计稿写的是「写操作挂审批链」，落地时改成**按工具放行**：
   一次登录要点十几次，逐次 HITL 等于不可用。放行边界是策略规则（哪些 Agent 能调
   `browser.click` 等）；真要人工确认，把工具行的 `requires_approval` 或策略规则的
   `approval_flow_id` 打开即可——代码不写死，交给管理员配。
6. **参数校验前移到启动浏览器之前**：`run_browser_tool` 先算好 `kwargs` 再 `get_session`，
   一个错 ref 不会让服务端白开一个 Chrome。有专门的用例钉住这条。
7. **面板只展示截图产物，不内嵌图片**：`last_screenshot` 回 `artifact_id` / `path`，
   图片本身走已有的 `/artifacts/{id}/download`（要鉴权，不能直接 `<img src>`）。
   等产物中心支持内嵌预览时再换成缩略图，避免面板自己再造一套取字节的通道。
8. **`eval_js` 从「不做」改成「双开关 + 强制审批」**：§8 原来写的是不提供。真做起来发现
   拦不住也比藏起来更可控——运维明确打开 + 每次调用人批，比让模型绕去执行器跑 `curl`
   更可审计。默认仍然不注册，`requires_approval` 写死在注册代码里，不靠管理员记得配。

### 13.3 验证

| 验证 | 命令 | 结果 |
|---|---|---|
| 浏览器接线单测 | `pytest tests/tooling/test_browser_tools.py -q` | 40 passed / 1 skipped（真实 Chrome 用例默认跳过） |
| 会话接口单测 | `pytest tests/tooling/test_browser_api.py -q` | 10 passed：租户隔离、开关关闭、跨租户 404、快照排序 |
| 真实浏览器冒烟 | `BROWSER_E2E=1 pytest tests/tooling/test_browser_tools.py -k real_browser` | 通过：本地静态站上 导航 → 结构化 DOM 取 ref → `fill` → `click` → `wait(text=…)` → 截图落 PNG → `eval_js` 读回文本 → 去第二页再 `go_back`（Windows + 本机 Chrome） |
| 进程回收 | 冒烟后 `Get-Process chrome` | 0 个：`close_all()` 真的把 Chrome 杀了，没有泄漏 |
| 回归 | `pytest tests/tooling -q` | 全绿 |
| 前端类型 | `npx tsc -b`（frontend/） | 通过 |
| 风格 | `ruff check` / `ruff format --check` | 无问题 |

**没有验证到的**：容器内的 headless 起浏览器（`--no-sandbox` 由上游按内核能力自动加）、
PostgreSQL、多 worker 部署。前两项要在 CI/镜像里跑一遍才算数；面板只做了类型检查与
本地联调思路的验证，没有跑真实浏览器里的点击（前端 e2e 套件没覆盖这个页面）。

### 13.4 运维怎么开

```bash
# 1) 装依赖（镜像里已进 requirements.txt）
pip install -r backend/requirements.txt

# 2) 打开开关，重启后端（播种发生在启动时）
BROWSER_ENABLED=true
# 可选：指定 Chromium 路径、限制可访问域名
BROWSER_CHROME_BIN=/usr/bin/chromium
BROWSER_ALLOWED_HOSTS=example.com,corp.internal

# 3) 给需要浏览器的 Agent 加 allow 规则（否则 deny-by-default 拦掉）
#    POST /api/v1/policy-rules
#    {"tool_name":"browser.navigate","effect":"allow","priority":100}
#    只读与写操作都要单独放行；按 Agent 收窄就再加 {"agent_id":"<agent>"}。
#    建议先只放只读三个，确认站点范围后再放 click / fill / type / press / select。
```

开起来之后在「运行监控 → 浏览器」（`/browser`）看当前会话：最近动作、当前页面、
最近截图、空闲时长，以及「断开」。断开只关 Chrome，不删登录态。

回滚：把 `BROWSER_ENABLED` 改回 `false`。执行期会再查一次开关，所以**不用重启也立即失效**；
已注册的工具行留在库里，下次播种也不会再补建。

