# 借鉴 sandbox-runtime（srt）的设计与搬运计划

> 来源：[anthropics/sandbox-runtime](https://github.com/anthropics/sandbox-runtime)
> 参考版本：`main` 分支 `47408b1994099a3c42dbb849e95d225dbfabaf2b`（2025）
> 许可证：Apache License 2.0，Copyright 2025 Anthropic
> 状态：设计已定；egress proxy Unix socket、bwrap/OCI 网络白名单、SOCKS5、代理 token 认证、拒绝事件 JSONL、任务结果 `violations`、审计记录/详情/网络事件页、独立网络事件存储/查询接口/SSE 推送、按工具与命令前缀收窄（静态与运行时动态规则）、bwrap 最小 seccomp denylist 与 Landlock helper、真实 executor+proxy+bwrap E2E（fake systemd-run）、auto/默认选择、Windows ACL 崩溃恢复与 AppContainer 网络阻断测试已实现；Windows 当前路线已确定为 AppContainer，不叠加 WFP/写受限 token
> 关联文档：[独立沙箱包](sandbox-package.md)、[执行器沙箱后端](executor-sandbox-backends.md)、
> [网络白名单](executor-network-allowlist.md)、[桌面 Shell 沙箱](../operations/shell-execution.md)

## 1. 为什么要借鉴

我们当前的沙箱由三层组成：

1. `prism-shell` 负责桌面原生执行（macOS Seatbelt、Windows AppContainer、Linux bwrap）；
2. `prism-sandbox` 是独立 Rust 包，已经支持 Docker、bwrap、OCI 和 Firecracker；
3. `rust-executor` 负责协议、任务、超时、日志、产物和工作区配额。

这个分层与 srt 的定位并不相同：srt 是面向单用户开发机的“进程沙箱 + 网络代理”运行时，不处理镜像、rootfs、cgroup、任务编排和产物收集。它的价值在于把**不依赖容器/daemon 的操作系统级限制**做得更完整，尤其是：

- 网络访问通过宿主代理强制，而不是在沙箱里读一个可被绕过的 DNS 配置；
- Linux 使用 bwrap 的隔离网络命名空间，再用沙箱内的 `socat` 把本地代理端口接到宿主 Unix socket；
- Windows 使用独立沙箱账户、WFP 出网限制、写受限 token 和 ACL 生命周期管理；
- 违规事件能被归属到具体命令；
- 配置失败时明确报错，不悄悄退回更弱模式。

因此，srt 是 `prism-sandbox` 的**后端能力参考**，不是 `rust-executor` 的替代品。借鉴原则仍然是不自研隔离原语，只组合成熟组件和操作系统机制。

## 2. srt 的关键实现（与本项目相关的部分）

### 2.1 Linux 网络

srt 的 Linux 实现在 `src/sandbox/linux-sandbox-utils.ts` 中：

- `bwrap --unshare-net` 创建没有外部网卡的命名空间；
- 宿主侧用 `socat` 建立 Unix socket 到宿主代理的桥接：
  - `UNIX-LISTEN:<socket>` → `TCP:<host-proxy>`
- 沙箱内 bind 这些 Unix socket，并启动监听本地端口的 `socat`：
  - `127.0.0.1:3128` → HTTP 代理 Unix socket
  - `127.0.0.1:1080` → SOCKS5 代理 Unix socket
- 用 `HTTP_PROXY` / `HTTPS_PROXY` 等环境变量把普通 HTTP 客户端导向沙箱内监听器；
- 宿主代理负责域名白名单、端口、解析后的 IP 和拒绝事件。

这种做法的核心不是 `socat` 本身，而是**把策略执行点放在宿主代理，把网络命名空间做成没有任何直达外网的通道**。沙箱内即使有一个程序不遵守代理环境变量，它也只能访问 loopback，不能直连外网。

### 2.2 代理与违规事件

srt 的代理支持 HTTP(S) 和 SOCKS5，并把每个命令的代理身份编码在 `Proxy-Authorization` 的用户名中，以便把拒绝事件归属到命令。它还记录了路径越界、网络拒绝等行为，供上层展示和审计。

这提示我们：网络白名单不能只回答“是否放行”，还应回答“哪个任务、哪个命令、访问了什么、为什么被拒”。

### 2.3 Windows

srt 的 Windows 辅助程序是一个 Rust crate（`vendor/srt-win-src`），包含：

- 专用低权限沙箱账户和登录时使用的 broker/runner 两跳启动；
- 按账户 SID 生效的 WFP 出网限制；
- `CreateRestrictedToken` 构造的写受限 token；
- ACL/ACE 与持久化记录，用于异常退出后的恢复；
- 对 token 替换、系统服务转发等残余风险的行为探针。

这部分与我们的 Windows `native` 模式目前使用的 AppContainer + Job Object + 临时 `icacls` 相比，在**出网限制、写受限 token 和已知绕过说明**上更完整；ACL 崩溃恢复已通过 marker 文件与下次启动清理补齐。但它也引入了持久账户和安装步骤，不能在不做产品决策的情况下直接整体替换。

**当前 Windows 路线结论**：继续使用 AppContainer + Job Object + 临时 ACL，不引入持久沙箱账户、WFP 出网规则或写受限 token。AppContainer 本身不授予网络能力，已有测试证明沙箱内可执行程序无法连接宿主本地端口；写受限 token 会额外要求为临时限制 SID 维护 ACL，与当前按 AppContainer SID 授予项目目录权限的模型重复。此取舍的代价是：如果未来需要“允许受控出网”或“持久账户级策略”，必须重新评估 WFP 与写受限 token，不能把 AppContainer 路线描述成已经具备这些能力。

## 3. 已实现范围

### 3.1 已实现

先打通 **bwrap 网络白名单**，随后用同一套中继补齐 OCI，目标是不需要 Docker 也能把沙箱网络限制在宿主代理之后：

1. `egress_proxy` 增加 Unix socket 监听。环境变量 `EXECUTOR_EGRESS_SOCKET` 指定路径，TCP 监听继续保留给 Docker 后端。
2. `prism-sandbox` 的 `NetworkPolicy` 增加宿主代理 Unix socket 路径。
3. bwrap 计划在 allowlist 模式下：
   - 把宿主 Unix socket 只读 bind 到沙箱 `/run/prism/egress.sock`；
   - 在沙箱内启动 `socat`，把 `127.0.0.1:3128` 转发到该 Unix socket；
   - 给沙箱进程设置 `HTTP_PROXY` / `HTTPS_PROXY` 等变量；
   - 用 `/bin/sh -c` 包一层启动中继，然后把原始 argv 作为位置参数 `exec` 过去。
4. `rust-executor` 的 light 路径读取 `EXECUTOR_EGRESS_SOCKET`，传给 bwrap 请求。
5. OCI 计划在 allowlist 模式下挂 tmpfs `/run/prism`、只读 bind socket，并要求 rootfs 内存在 `socat` 与 `/bin/sh`；同样用 `/bin/sh -c` 包装中继并注入代理环境变量。
6. 如果 allowlist 模式下没有 socket、socket 不是 Unix socket、或缺少所需工具，显式失败，不退回禁网，也不退回 Docker。
7. 代理同时支持 HTTP 与 SOCKS5，沙箱内中继额外监听 `127.0.0.1:1080`；环境变量额外设置 `ALL_PROXY`/`all_proxy` 为 `socks5h://127.0.0.1:1080`。Docker 后端也注入同样的 `ALL_PROXY`；配置 `EXECUTOR_EGRESS_TOKEN` 时要求 token 认证，用户名由执行器设为 job id。
8. 后端 Settings 显式把 `EXECUTOR_EGRESS_SOCKET` 与 `EXECUTOR_OCI_*` 传给 executor 子进程，保证只写在 `backend/.env` 时也能被 Rust executor 读到。

本次实现与 srt 的一处有意差异：srt 的宿主代理监听 TCP，因此还需要在宿主启动 `socat` 桥接 Unix socket；我们的 `egress_proxy` 是自有进程，可以直接监听 Unix socket，省掉宿主侧桥接进程，减少一个需要清理的进程和竞态。这是对 srt 设计的适配，不是逐行移植。

### 3.2 当前仍不提供

- **按命令白名单**：已支持服务端按工具和命令前缀收窄全局白名单（最长前缀生效），并按 job id 写入/读取每任务规则；同一工具内的动态命令前缀规则已通过数据库/API 支持运行时注册、停用和删除，静态工具规则仍优先。
- **Windows WFP/写受限 token（当前路线不采用）**：ACL 崩溃恢复已实现；AppContainer 路线已通过无网络能力测试。WFP/写受限 token 属于持久沙箱账户路线，当前产品不采用；若未来支持受控出网或持久账户策略，再重新评估。
- **违规事件**：代理拒绝已可写入 JSONL，并在配置 token 与事件文件时进入执行结果 `violations`、`network.egress.denied` 审计记录、派生 `network_egress_events` 表、网络事件页和 SSE 推送；审计面板详情也会列出违规条目。seccomp/路径事件尚未接入。

## 4. 数据流（bwrap / OCI）

```
rust-executor
  └─ EXECUTOR_EGRESS_SOCKET=/run/prism/egress.sock
      └─ bwrap --unshare-all
          ├─ bind /run/prism/egress.sock (ro) ← host egress proxy Unix socket
          ├─ /bin/sh -c "socat TCP4-LISTEN:3128 ... UNIX-CONNECT:/run/prism/egress.sock & exec \"$@\"" ...
          └─ user command
              HTTP_PROXY=http://127.0.0.1:3128
```

OCI 使用同一路径：配置里把 `/run/prism` 挂成 tmpfs，再把宿主 socket 文件只读 bind 到 `/run/prism/egress.sock`，进程参数包一层 `/bin/sh -c ... exec "$@"`。OCI 不需要宿主侧 socat，但 rootfs 必须自带 `socat` 和 `/bin/sh`。

两种后端的中继都同时监听 `127.0.0.1:3128`（HTTP）和 `127.0.0.1:1080`（SOCKS5），并分别通过 `HTTP(S)_PROXY` 与 `ALL_PROXY` 暴露给沙箱进程。

- 宿主 egress proxy 同时提供 TCP（Docker 容器网络）和 Unix socket（bwrap）。
- bwrap 的 network namespace 中只有 loopback；用户命令无法绕过代理直连外网。
- 代理仍按 `EXECUTOR_EGRESS_ALLOWLIST` 做全局域名/IP/端口判断。
- bwrap 的 `/run/prism` 由 `--dir` 创建，socket 文件以只读方式 bind；沙箱内看不到宿主其他路径。

## 5. 安全边界

1. **socket 目录是权限边界**。代理默认无认证；配置 token 后仍需把 socket 放在执行器用户可访问、其他不可信本地用户不可访问的目录中。建议目录权限 `0700`、socket 仅属主可读。不要把 socket 放在 world-writable 的公共目录。
2. **socket 路径由宿主/运维配置**，不来自模型或任务参数。模型只能提交网络白名单规则，不能指定宿主代理路径。
3. **allowlist 模式必须和网络命名空间同时成立**。`bwrap --unshare-all` 保证没有外部网卡；如果未来引入不隔离网络的后端，不能只靠 `HTTP_PROXY` 环境变量就声称“有白名单”。
4. **SOCKS5 已支持，但不会自动配置所有客户端**：代理提供 SOCKS5 并注入 `ALL_PROXY`；SSH 等不读取标准代理环境变量的程序仍需要调用方显式配置。
5. **loopback 仍可被用户程序使用**：用户可以在沙箱内启动自己的本地服务；这不是越界。代理监听器只监听 loopback；配置 token 时沙箱内程序仍可读取环境变量中的 token 并使用代理。
6. **规则仍以服务端配置为准**。可按服务端工具名把全局列表收窄成子集，并为每个 job 写规则文件；调用方仍不能自带规则。归属依赖共享 token，不是防伪身份。
7. **依赖 `socat`**：它属于宿主工具链的一部分。bwrap 已把 `/usr`、`/bin` 等只读 bind 进沙箱，因此宿主标准路径下的 `socat` 在沙箱内可见；如果部署把 socat 放在非标准路径，必须确保它在沙箱的 bind 路径或 PATH 中。

## 6. 验证计划

### 6.1 自动化

- `prism-sandbox`：
  - NetworkPolicy 在 none 模式拒绝 proxy_socket/proxy_auth；
  - bwrap allowlist 在缺少 socket / 非 socket 文件时显式失败；
  - 有 socket 且 socat 可用时，计划包含 `/run/prism` bind、relay 命令和带 token 的代理环境变量；
  - 现有 bwrap 禁网、输入只读绑定、systemd-run 限额测试保持通过；
  - x86_64/aarch64 下默认注入最小 seccomp denylist，真实 bwrap 中
    `unshare(CLONE_NEWUSER)` 返回 EPERM；x86_64 下 32-bit compat 程序不会因架构
    校验被终止且 `unshare` 返回 EPERM；fake `systemd-run` 外层包装也可启动；
  - OCI rootful 已用 crun + python:3.12-slim rootfs 验证资源上限与只读根路径；
  - `tests/systemd_real.rs` 在可用 user/system bus 环境运行真实
    `systemd-run --scope` + bwrap 限额测试，当前 WSL 因 bus 不可用显式跳过；
  - executor 在 Landlock 可用时通过自身 helper 施加只读根和可写 workspace/tmp/dev
    规则，实测允许根之外的目录写入被拒绝；
  - CI 安装 bubblewrap + socat 后，真实 bwrap 执行、输入绑定、白名单中继和
    seccomp 测试会实际运行；CI 还会运行 `scripts/e2e_bwrap_proxy.py`，覆盖真实
    executor、沙箱内代理中继、每任务规则、事件归属与 `violations` 回传，使用
    fake `systemd-run`。
- `egress_proxy`：
  - Unix socket 监听能完成一次允许目标的 HTTP 请求；
  - SOCKS5 握手、允许目标的 CONNECT、非白名单目标的拒绝以及 Unix socket 上的 SOCKS5 都有测试；
  - token 配置后 HTTP 返回 407、SOCKS5 要求用户名密码；错误密码被拒；
  - 配置事件文件后，被拒绝的 HTTP 目标写入包含 job id 的 JSONL；
  - 配置规则目录后，按 job 文件覆盖全局列表，缺失规则文件的目标被拒绝；
  - TCP 监听行为不变。
- 执行器：
  - light 路径把 `EXECUTOR_EGRESS_SOCKET` / `EXECUTOR_EGRESS_TOKEN` 传入 `NetworkPolicy`；
  - 缺 socket 时 allowlist 失败而不是退回禁网。
- backend / 规则目录：
  - 按工具白名单只能取全局列表的子集，超出时在任务开始前失败；
  - 命令前缀按最长匹配收窄，且命令条目必须是当前工具白名单的子集；
  - 任务期间存在 `<job_id>.rules`，任务结束后删除；
  - executor 结果含 `violations` 时写 `network.egress.denied` 审计记录和
    `network_egress_events` 行，并通过 `GET /api/v1/network-egress-events` 查询；
  - `GET /api/v1/network-egress-events/stream` 以 SSE 推送新事件，支持与列表
    相同的筛选；前端带认证的 fetch 能解析该流，并用 `Last-Event-ID` 断线重连；
  - 工具审计面板详情展示 `violations` 的 host/port、协议、方法与原因。
- Windows 桌面沙箱：
  - `cargo test --bin prism-shell` 覆盖 marker 活跃时不被清理、失效 marker 被删除；
  - 手工杀掉正在运行的原生任务后，下次 `prism-shell` 清理了 marker 与项目 ACL（`icacls` 中不再有 AppContainer SID）。

### 6.2 手工冒烟（Linux）

本阶段已在 WSL 中用以下组合做过等价手工验证：

- bubblewrap 0.9.0
- socat 1.8.0.0
- `--unshare-all`
- 只读 bind 一个 Unix socket 文件到 `/run/prism/egress.sock`
- 沙箱内 `socat TCP4-LISTEN:3128 ... UNIX-CONNECT:/run/prism/egress.sock &`
- 沙箱内 Python 客户端通过 `127.0.0.1:3128` 连到宿主 Unix socket
- 结果：loopback 可用，数据经 Unix socket 到达宿主，bwrap 退出码为 0
- 对照：在新 network namespace 中不拉起 loopback 时 `connect(127.0.0.1)` 报 `ENETUNREACH`；bubblewrap 路径能工作

OCI 路径也用 runc 与 crun 做过手工验证（rootless）：

- rootless user namespace + network namespace；
- rootfs 通过 bind 挂载宿主工具链；
- `/run/prism` tmpfs + 宿主 socket 文件只读 bind；
- rootfs 内 socat 监听 `127.0.0.1:3128`，转发到 `/run/prism/egress.sock`；
- 客户端 `connect(127.0.0.1:3128)` 成功，退出码 0；
- 无 hook 时 loopback 仍可用；带 `ip link set lo up` 的 prestart hook 在 rootless 下反而因权限失败，因此最终实现不使用 hook。

## 7. 后续阶段

1. **OCI allowlist（已实现）**：使用 rootfs 内的 `socat`/`/bin/sh`，配置里挂 tmpfs `/run/prism` 并 bind 宿主 socket。已用 runc 与 crun 验证 rootless + network namespace + 容器内中继；rootful 已在 WSL 用 crun + python:3.12-slim rootfs 验证（含资源上限），rootful 不依赖 `systemd-run`；rootless 的真实 `systemd-run` 组合仍受当前 WSL user bus 限制，CI 用 fake runner。
2. **按命令白名单**：已实现服务端按工具/命令前缀收窄与每任务规则文件（job id + token 归属）；已支持同一工具内按命令前缀在运行中动态注册/撤销，静态配置优先且动态规则仍受全局/工具白名单约束。
3. **Windows 原生加固**：ACL 异常退出恢复已实现（marker 锁与启动清理）；AppContainer 网络阻断有测试覆盖；当前路线确定不采用 WFP 和写受限 token。若未来改为持久沙箱账户并复制 `srt-win-src` 源码，必须保留 Apache-2.0 版权声明和 NOTICE。
4. **违规事件**：代理拒绝已进入结果 `violations`、审计日志、审计详情、独立事件表、网络事件页与 SSE 推送；路径拒绝和 seccomp 事件仍待补。
5. **auto / 默认切换（已实现）**：backend 默认改为 `auto`，按任务优先选择 OCI（镜像有登记 rootfs）→ bwrap（可用，allowlist 还需 socket/socat）→ Docker。显式后端不回退。
6. **bwrap seccomp / Landlock（已实现）**：x86_64/aarch64 默认注入最小 seccomp denylist，危险 syscall 返回 `EPERM`；x86_64 下 i386 compat 使用独立拒绝表；包装器保证 systemd-run 不传额外 fd。executor 在 Linux 且内核支持时通过自身 helper 在挂载后施加 Landlock；完整 seccomp allowlist 与其他架构仍未接入。

## 8. 代码映射

| 变更 | 文件 |
| --- | --- |
| 代理 Unix socket 配置与 HTTP/SOCKS5 监听 | `backend/app/services/execution/egress_proxy.py` |
| 环境变量示例 | `backend/.env.example` |
| 网络策略新增宿主 socket | `packages/sandbox/src/spec.rs` |
| bwrap 中继计划 | `packages/sandbox/src/backend/bubblewrap.rs` |
| 共享网络校验/中继脚本 | `packages/sandbox/src/backend/net.rs` |
| OCI 中继配置 | `packages/sandbox/src/backend/oci.rs` |
| light 路径传 socket | `rust-executor/src/light.rs` |
| Docker 注入 ALL_PROXY | `rust-executor/src/docker.rs` |
| 后端 Settings 与子进程环境 | `backend/app/core/config.py`、`backend/app/services/execution/executor_client.py` |
| auto 后端选择 | `rust-executor/src/sandbox.rs`、`rust-executor/src/main.rs` |
| 设计文档 | 本文件 |

## 9. 许可证与归属

srt 使用 Apache License 2.0。本阶段代码是为 Prism 数据结构重写的 Rust/Python 实现，未逐行复制 srt 源码；但网络中继的架构和启动脚本形态参考了 srt 的公开实现。后续若直接复用 `vendor/srt-win-src` 或 `src/sandbox/*.ts` 的代码片段，必须在对应文件保留版权声明，并在仓库根 `NOTICE` 中说明衍生关系。
