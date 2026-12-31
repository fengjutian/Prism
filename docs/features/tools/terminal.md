# 受控命令控制台（终端）+ 终端会话

> 对标：Octop `api/routers/terminal` + `infra/agents/workspace`。
> 状态：**已实现**（白名单命令 + 逐条审计；单次执行每次独立容器，
> 会话模式共享一个会话工作区，**默认关闭**）。
> 另有**宿主直跑**后端（无 Docker 的开发机用，非隔离、默认关闭，见 §8）。
> 设计稿：[gap-closing-plan.md](../planning/gap-closing-plan.md) §6.4（高风险项）。

## 1. 问题 → 根因 → 方案 → 边界

**问题**：受控命令控制台已实现，但**命令之间什么都不保留**——每次执行都起一个
干净容器、跑完即销毁。要连续排查一个目录（先 `cd`、再 `ls`、再 `grep`）就得
把当前目录反复写进命令里；上一次命令生成的文件也拿不到。

**根因**：执行器协议是「一次调用一个容器」（`backend/app/services/execution/executor_client.py:262`），
不是会话协议。改造协议要动 Rust 侧的消息类型与连接生命周期，代价与风险都高。

**方案**：**不动执行器协议**。会话只是让连续几次调用**复用同一个工作区目录**：

- `rust-executor/src/docker.rs:204` 里 workspace 本来就是 `:rw` 挂载
  （只有 `inputs` 是 `:ro`，见 `rust-executor/src/docker.rs:210`），
  所以「工作区可写」不需要改 Rust；
- `ExecutorClient.run()` 增加可选的 `workspace_dir` 参数
  （`backend/app/services/execution/executor_client.py:262`）：
  传了就复用、不创建也不删除；不传时行为与以前**逐字节一致**；
- 会话层在**进程内**维护会话（`backend/app/services/execution/terminal_sessions.py:123`），
  给工作区一个生命周期：硬 TTL + 空闲回收 + 每租户会话数上限。

**边界**（这一节是重点）：

| 维度 | 边界 |
|---|---|
| 命令范围 | **仍然只有白名单**（`backend/app/services/execution/terminal.py:31`），不是任意 shell |
| 人在环 | **不做审批**——调用方已持 `write:agents`，命令只读，能写的只有会话自己的临时目录 |
| 存活上限 | 硬 TTL **10 分钟** + 空闲 **5 分钟**回收 + 每租户最多 **4** 个会话 |
| 工作区 | 会话级临时目录，容器内可写；**会话结束即回收**；不挂任何宿主指定目录 |
| 持久化 | **不建表**。会话是进程内状态，后端重启即失效（与 `run_stream.RunHub` 同款先例） |

## 2. 白名单与校验

`pwd ls cat head tail wc grep find du df file stat sort uniq cut tr echo env uname whoami id date`

校验流程（`backend/app/services/execution/terminal.py:146`）：

1. 命令长度 ≤ 500；
2. 出现 `; & | ` $ > <` 或换行 → 422（**不做**「引号里算安全」的猜测）；
3. `shlex.split` 解析，取 `argv[0]` 的 basename 查白名单；
4. **查危险选项**（见下）；
5. 每个 token 用 `shlex.quote` 拼回去，再交给执行器（`sh -lc`）——
   用户原文永远不会直接进 shell；
6. 超时 0.5–10 秒（默认 5），镜像固定为 `EXECUTOR_IMAGE`。

### 2.1 危险选项：`find -exec` 逃逸（本次修掉的真问题）

原实现只禁了字符，**没禁选项**。于是：

```
find . -exec touch pwned +
```

这条命令里没有任何被禁字符（`; & | ` $ > <` 换行一个都没有），
但 `find` 会替我们执行 `touch`——白名单就此失效，只读命令变成了任意程序执行。

现在按命令分别列出危险选项（`backend/app/services/execution/terminal.py:66`）：

| 命令 | 拒绝的选项 | 原因 |
|---|---|---|
| `find` | `-exec` `-execdir` `-ok` `-okdir` | 执行任意程序 |
| `find` | `-delete` | 删文件 |
| `find` | `-fprintf` `-fprint` `-fls` | 写文件 |
| `sort` | `-o` `--output` | 写文件 |

匹配三种写法（`backend/app/services/execution/terminal.py:116`）：独立 token（`-exec`）、
长选项带值（`--output=out`）、短选项连写值（`-oout`）。

> 修这条之前没被测试覆盖——原来的用例只测了 `;` / 管道 / `$()` / 重定向 /
> 反引号 / 换行 8 种字符级绕过。现在补了 13 条选项级用例。

## 3. 接口

| 端点 | 权限 | 说明 |
|---|---|---|
| `GET /api/v1/terminal/commands` | `read` | 白名单与上限；带 `sessions_enabled`（部署属性） |
| `POST /api/v1/terminal/exec` | `write:agents` | `{command, timeout_seconds?}` → stdout/stderr/exit_code/duration |
| `POST /api/v1/terminal/sessions` | `write:agents` | 建会话 → 会话 id / 当前目录 / 到期时间 |
| `GET /api/v1/terminal/sessions` | `read` | 本租户的会话列表 |
| `GET /api/v1/terminal/sessions/{id}` | `read` | 会话详情 + 最近命令历史 |
| `POST /api/v1/terminal/sessions/{id}/exec` | `write:agents` | 在会话里执行一条命令 |
| `GET /api/v1/terminal/sessions/{id}/files` | `read` | 会话工作区的文件清单 |
| `DELETE /api/v1/terminal/sessions/{id}` | `write:agents` | 关会话并回收工作区 |

审计：`terminal.exec` / `terminal.session.create` / `terminal.session.exec` /
`terminal.session.close`（allow / deny 都记），只记命令前 200 字符，不记输出。
会话内的执行**先审计后执行**：审计先落库，再进容器（宿主模式同理）。
审计 `detail` 带 `backend`（`executor` / `host`），事后能分清哪条命令跑在容器里、
哪条跑在宿主上。
隔离执行器未启用时返回 501，**不会静默降级**到宿主 `subprocess`；宿主直跑是一道
显式开关（`TERMINAL_LOCAL_ENABLED`，默认关闭，见 §8）。

## 4. 会话模式

### 4.1 工作区

会话创建时在宿主上建一个临时目录（`agent-session-*`，落在 `EXECUTOR_WORKDIR` 下，
没配就是系统临时目录），容器内挂到 `/workspace` 且 `:rw`。
同一条会话里的每条命令**复用同一个目录**（`backend/app/services/execution/terminal_sessions.py:281`），
所以前一条命令写下的文件，后一条命令看得到。

会话关闭、过期或被回收时，目录一起删掉（`backend/app/services/execution/terminal_sessions.py:411`）。
**没有任何用户指定的宿主路径会被挂载**——这是它与「宿主可写挂载」的根本区别。

### 4.2 `cd` 是会话状态，不进容器

`cd` **不在白名单里**（白名单是「在容器里跑的只读命令」）。
会话模式把它当成**会话自己的目录状态**处理（`backend/app/services/execution/terminal_sessions.py:220`）：

- 目标路径解析后必须落在会话工作区内（`..` 逃逸、绝对路径指向别处一律 422）；
- 目标必须真实存在且是目录——工作区是宿主上的真实目录，所以能直接校验；
- 后续命令会被加上 `cd <容器内路径> && ` 前缀（**我们自己加的**，
  前缀来自会话状态而不是用户原文）。

### 4.3 生命周期

| 限制 | 默认值 | 配置项 |
|---|---|---|
| 硬 TTL（从创建算起） | 600 秒 | `TERMINAL_SESSION_TTL_SECONDS` |
| 空闲回收 | 300 秒 | `TERMINAL_SESSION_IDLE_SECONDS` |
| 每租户并发会话数 | 4 | `TERMINAL_SESSION_MAX_PER_TENANT` |
| 单会话命令数 | 200 | `TERMINAL_SESSION_MAX_COMMANDS` |
| 单会话工作区体积 | 20 MiB | `TERMINAL_SESSION_MAX_WORKSPACE_BYTES` |

到期由两道机制回收：每次访问注册表时顺手扫一遍
（`backend/app/services/execution/terminal_sessions.py:123`），外加一个 30 秒的后台循环
（`backend/app/services/execution/terminal_sessions.py:411`，随应用 lifespan 启停，
见 `backend/app/main.py`）。**没有 API 调用时工作区也会被回收。**

### 4.4 多租户

会话注册表以 **(tenant_id, session_id)** 为键——**跨租户拿不到别人的会话**，
不用在每个入口再写一遍租户比较（`backend/app/api/v1/execution/terminal.py:90`）。

## 5. 前端

工作区侧栏「终端」页（`frontend/src/pages/workspace/terminal/TerminalPage.tsx`）：

- 顶部是「单次执行 / 终端会话」分段切换（`sessions_enabled` 为 false 时禁用并给出原因），
  下方说明文案跟着模式切换；
- 终端窗口带标题栏：当前目录、只读标记、清空日志；空态给出示例命令；
- 会话模式下多出：新建会话、会话下拉、关闭会话、剩余时间倒计时；
- 提示符在会话模式下显示当前目录；
- 输出按命令分组显示 stdout/stderr/exit code/耗时；
- 白名单做成可点的 chip（悬停显示说明），点击填入输入框并聚焦；
- ↑ / ↓ 翻命令历史，Enter 执行。

## 6. 明确不做

- **不做任意 shell**：不提供 `sh -lc <用户原文>`，不提供交互式程序
  （`vim`、`top`、`python` 这类不在白名单）。
- **不做人在环审批**：命令只读 + 写入范围限于会话临时目录，审批带来的
  摩擦大于收益。
- **不做宿主可写挂载**：不接受用户指定路径，不挂宿主目录。
- **不做隐式降级**：执行器没启用就返回 501，不会「顺手」改成宿主执行；
  宿主直跑要运维显式打开，且默认关闭（§8）。
- **不做 stdin 通道**：没有双向流，容器起一次跑一条命令。
- **不做会话持久化**：不建表；后端重启后会话全部失效。
- **不做多实例共享**：会话在进程内，多副本部署需要外部会话存储，这里不假装支持。

## 7. 测试

`backend/tests/execution/test_terminal.py`（31 条）：

- 目录列出白名单；白名单命令成功执行（假执行器捕获实际命令串）；
- 参数逐 token 引用（`cat "a b.txt"` → `cat 'a b.txt'`）；
- 8 种危险/未知命令（`rm`、解释器、`;`、管道、`$()`、重定向、反引号、换行）全部 422；
- **13 种危险选项**（`find -exec` / `-execdir` / `-ok` / `-okdir` / `-delete` /
  `-fprintf` / `-fprint` / `-fls`、`sort -o` / `-oout` / `--output=` / `--output`）全部 422；
- 危险选项匹配的三种写法单测；`sessions_enabled` 出现在目录响应里；
- 超时夹取；viewer 403；执行与拒绝都写审计；执行器未启用 501。

`backend/tests/execution/test_terminal_sessions.py`（21 条）：

- 默认关闭时端点 404；创建 / 列表 / 详情 / 关闭；
- 关闭会话会删掉工作区目录；
- 会话执行复用同一个工作区、命令前缀带当前目录；
- 多条命令共享一个工作区、会话计数与历史正确；
- `cd` 进已有目录生效、越界（`..`、`/etc`）422；
- 会话内危险命令 422 且**不进执行器**；
- 生命周期三类审计（allow / deny / close）都留痕；
- **先审计后执行**：容器启动之前 allow 审计已经在库里（用假执行器回查库钉住）；
- 被拒的命令**只**留 deny 一条，不会同时留下 allow；
- 跨租户拿不到别人的会话；
- 硬 TTL 与空闲回收；每租户会话数上限；单会话命令数上限；
- 文件清单端点；viewer 不能建会话。

`frontend/src/pages/workspace/terminal/TerminalPage.test.tsx`（7 条）：

- 服务端说会话没开时不给切；切到会话模式后命令走会话接口；
- 单次模式仍然走单次接口；
- 点击命令 chip 会填入命令并聚焦输入框；
- 清空日志不影响命令历史（↑ 仍然能召回上一条命令）；
- 宿主后端时显示常驻「非隔离」提示，容器后端不显示。

`backend/tests/execution/test_terminal_host.py`（16 条）：

- 目录响应报告 `backend`（默认 `executor`，开了宿主后 `host`）；
- 宿主专属拒绝：绝对路径、盘符路径、`..`、`~`、长选项带绝对路径、`find` 全部 422；
  同样的 `find` 在共享白名单层仍然合法（限制只属于宿主模式）；
- 真正跑一条 `pwd`：200、exit 0、`backend=host`；
- 审计 `detail.backend == "host"`；
- 会话模式复用宿主 cwd（`cd output` 后 `pwd` 落点正确）；
- 输出按上限截断；超时真的杀进程（不能等到 30 秒）；
- 环境变量不透传宿主密钥个例；`TERMINAL_LOCAL_PATH` 优先；找不到可执行文件 501；
  解析结果是绝对路径（不依赖 CreateProcess 的当前目录查找）。

> 宿主模式额外踩过一个 Windows 坑：`TEMP` 指向工作区时，Git 的 MSYS 运行时会把
> 该目录挂成 `/tmp`，`pwd` 于是打印 `/tmp`。现在 `TEMP`/`TMP`/`TMPDIR` 沿用宿主值，
> 并且子进程 `cwd` 先 `resolve()` 成真实长路径（临时目录常是 `CHARLE~1.FEN` 这种
> 8.3 短名）。

## 8. 宿主直跑后端（非隔离，默认关闭）

目标场景：**个人开发机、没有 Docker**。打开后命令在后端进程的宿主上直接执行，
不再经过 `agent-executor`。

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `TERMINAL_LOCAL_ENABLED` | `false` | 显式开关；打开时**优先于** `EXECUTOR_ENABLED` |
| `TERMINAL_LOCAL_PATH` | 空 | 额外加进 `PATH` 的目录（`os.pathsep` 分隔）。Windows 留空会自动识别 Git for Windows 的 `usr\bin`（coreutils） |

实现：`backend/app/services/execution/terminal_local.py`。

开发机上用启动脚本打开即可：`.\scripts\dev.ps1 --terminal-local`
（POSIX：`scripts/dev.sh --terminal-local`），它会注入 `TERMINAL_LOCAL_ENABLED=true`。

### 8.1 保留的边界

- 白名单、控制字符、危险选项校验**与容器模式完全一致**（复用 `terminal.py`，没有第二套）；
- **额外**拒绝 `find`（能遍历宿主全盘）、绝对路径（含盘符）、`..`、`~`；
- `cwd` 固定在工作区；单次执行用临时目录、跑完即删，会话模式复用会话目录；
- 不解 shell：`create_subprocess_exec(绝对路径, *argv)`，命令名先 `shutil.which` 解析成
  绝对路径，不依赖「当前目录优先」的查找；
- 环境变量只给最小集合（`PATH` / `HOME` / `TEMP` / 语言），宿主密钥、代理、会话令牌
  都不传给子进程；
- 输出按 `EXECUTOR_MAX_OUTPUT_BYTES` 截断（下限 1024），超时强杀，并发受
  `EXECUTOR_MAX_CONCURRENCY` 约束；二进制输出与容器模式一样只给固定说明。

### 8.2 明确没有的隔离

没有进程、文件系统、网络边界。绝对路径被拒只能拦住「直接伸手」——
`env` / `whoami` / `id` 仍然会暴露宿主身份，命令也能读工作区里的一切。
**多租户或企业部署不要打开**；前端在宿主模式下常驻一条「非隔离」提示，
审计 `detail.backend` 也会标成 `host`。

### 8.3 为什么不做成自动降级

执行器没启用时返回 501 是刻意的：自动落到宿主等于让「默认配置」把机器交给模型。
宿主模式必须是一次显式配置，代价（没有隔离）由运维自己承担。

