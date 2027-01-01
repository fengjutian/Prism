# 执行器网络白名单

<!-- acceptance: executor-network-rootful status: implemented_pending_env -->
验收状态：**rootful 与 `systemd-run` 限额组合尚未单独验证**（[验收证据](../../acceptance/evidence/executor-network-rootful.md)）

> 对标对象：Octop「沙箱容器可按白名单访问外部网络」（V0.3 Execution 补齐项）
> 状态：**已实现**
> 目标版本：V0.3

## 1. 问题

隔离执行器此前把网络**硬编码成完全断网**：

```text
docker run --rm --init --name agent-exec-<uuid> --network none ...
```

`--network none` 是对的默认值，但它是**唯一**的取值。没有白名单入口，
「让容器能访问某个 API」这件事就只能靠改代码或者改 Docker 参数硬来。

而需要出网的场景非常具体：

- 工具要调外部 API（天气、翻译、企业内部接口）；
- 工具要 `pip install` 一个依赖；
- 工具要抓一个网页。

这三类都被 `--network none` 挡死了。

## 2. 根因

**Docker 没有域名级放行能力。** `--network` 只有 `none` / `bridge` / `host` /
自定义网络这几种，**没有「只允许访问这些域名」**。

所以「白名单」这件事**不可能由 Docker 执行**，必须由别的东西执行——一个
**出口代理**：容器把 HTTP(S) 与 SOCKS5 流量指向代理，代理逐个目标判定放行与否。

这带来两个必须回答的问题：

1. **代理在哪、谁来跑？** 它是一个独立进程（不是 FastAPI 的一部分），
   必须由运维显式拉起。
2. **谁有权决定「能出网」？** 如果让模型或工具定义自带白名单，
   那等于模型可以自己给自己开网。所以**网络策略只能由服务端配置决定**
   （`EXECUTOR_*`），模型与工具定义一律不能自带。

## 3. 方案

三层，各自只做一件事：

| 层 | 位置 | 职责 |
|---|---|---|
| 策略层 | 后端 `network_policy()` | 按服务端配置决定 `none` / `allowlist` |
| 参数层 | Rust 执行器 | `allowlist` 时把容器指向代理，**不注入白名单明文** |
| 执行层 | 出口代理 | 真正判定每一个目标放行与否 |

### 3.1 策略层：网络策略只能来自服务端配置

`backend/app/services/execution/executor_client.py:136` 的 `network_policy()`：

```python
mode = (settings.executor_network_mode or "none").strip().lower()
if mode == "none":
    return {"mode": "none", "allowlist": [], "proxy": None}
if mode != "allowlist":
    raise AppError(ErrorCode.EXECUTOR_ERROR, f"未知的 EXECUTOR_NETWORK_MODE：{mode} ...")
```

配置项在 `backend/app/core/config.py:145` 起的四行：

| 环境变量 | 默认 | 含义 |
|---|---|---|
| `EXECUTOR_NETWORK_MODE` | `none` | `none`（完全禁网）或 `allowlist` |
| `EXECUTOR_EGRESS_ALLOWLIST` | 空 | 白名单条目（逗号分隔） |
| `EXECUTOR_NETWORK_PROXY` | 空 | 出口代理地址 `http://host:port` |
| `EXECUTOR_EGRESS_SOCKET` | 空 | 可选的代理 Unix socket 路径；bwrap/OCI 等非 Docker 后端使用 |
| `EXECUTOR_EGRESS_TOKEN` | 空 | 可选代理共享 token；设置后 HTTP/SOCKS5 都要求认证 |
| `EXECUTOR_EGRESS_EVENT_LOG` | 空 | 可选 JSONL 文件；记录被白名单拒绝的 HTTP/SOCKS5 目标 |
| `EXECUTOR_EGRESS_RULES_DIR` | 空 | 可选每任务规则目录；backend 写 `<job_id>.rules`，代理按 job id 读取 |
| `EXECUTOR_EGRESS_TOOL_ALLOWLISTS` | 空 | 可选 JSON 映射；按服务端工具名收窄全局白名单，只能是全局列表的子集 |
| `EXECUTOR_EGRESS_COMMAND_ALLOWLISTS` | 空 | 可选 JSON 映射；按服务端命令前缀继续收窄，最长前缀生效 |
| `EXECUTOR_EGRESS_DYNAMIC_RULES_ENABLED` | `false` | 启用数据库/API 维护的动态命令前缀规则；静态工具条目优先 |

**全局白名单只有一个上限来源**：`EXECUTOR_EGRESS_ALLOWLIST`。
出口代理用它执行放行；后端也读它（`config.py:153`）填进请求，
只是为了让执行器确认「确实声明了白名单」。可选的
`EXECUTOR_EGRESS_TOOL_ALLOWLISTS` 只能按服务端配置把某个工具收窄为它的子集，
模型与工具定义不能自带；真正生效的每任务列表由 backend 写入规则目录，
代理按认证后的 job id 读取。

> 为什么不在请求里让模型自带白名单：调用方能写白名单就等于能申请宿主级出网权限。
> 规则语义也只在代理里实现一遍——执行器不再解析 CIDR 与端口，
> 只做形状校验（`protocol.rs:328`）。

### 3.2 参数层：执行器只注入代理地址，不注入白名单

`rust-executor/src/docker.rs:144` 的 `build_isolation_args`：

```rust
match job.network.mode.as_str() {
    "allowlist" => { args.push("--network"); args.push(job.egress_network); }
    _           => { args.push("--network"); args.push("none"); }
}
```

allowlist 模式再注入 HTTP(S) 与 SOCKS5 环境变量（大小写都注入，因为不同客户端
认的键不一样）：

```rust
for key in ["HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"] {
    args.push("-e");
    args.push(format!("{key}={proxy}"));
}
// 同一 TCP 端口的 SOCKS5；ALL_PROXY 使用 socks5h，由代理解析域名
for key in ["ALL_PROXY", "all_proxy"] {
    args.push("-e");
    args.push(format!("{key}={socks5h_proxy}"));
}
```

**白名单明文不进容器**。容器里能看到的东西，模型就可能看到——
把白名单塞进容器等于告诉模型「你还能访问哪些地方」，
对容器内的恶意代码也没有任何额外保护价值（它可以自己发起请求，
由代理去判定）。

### 3.3 执行层：出口代理

`backend/app/services/execution/egress_proxy.py`，纯标准库 + asyncio，
入口 `python -m app.services.execution.egress_proxy`。

#### 规则语义（代理是唯一解释规则的地方）

| 写法 | 含义 |
|---|---|
| `example.com` | 精确主机名，**只匹配自身**，不匹配子域 |
| `.example.com` | 后缀，匹配多级子域（`a.b.example.com`），**不匹配裸域** |
| `10.0.0.0/8` | CIDR，按目标**解析后**的 IP 匹配 |
| `example.com:8443` | 主机名 + 端口 |

端口策略由 `EXECUTOR_EGRESS_ALLOWED_PORTS`（默认 `80,443`）统一控制，
对**所有**规则生效。带显式端口的规则要求端口**既**匹配自己
**又**落在允许端口表里。

#### 判定链（`evaluate_target`，`egress_proxy.py:329`）

1. 规范化主机名（去空白、去方括号、转小写、去尾点）；
2. 代理**自己**用 `getaddrinfo` 解析目标（`resolve_target_ip`，
   `egress_proxy.py:253`）——不用容器的解析结果；
3. 逐个检查解析出的 IP：落在**私有 / 环回 / 链路本地 / 组播 / 保留**段的
   （`is_internal_ip`，`egress_proxy.py:232`）**默认拒绝**，
   只有被某条**端口也匹配**的 CIDR 规则显式覆盖时才可用；
   一个可用 IP 都没有 → 拒绝（fail closed）；
4. 规则匹配：主机名规则只授权解析到的**公网** IP，
   CIDR 规则只授权网段内的 IP；
5. 命中即放行，返回**已授权的 IP 列表**——代理只连这些 IP。

第 5 步是 **DNS rebinding 防护**：判定用哪个 IP，连接就用哪个 IP，
不做二次解析。域名先解析到公网、通过检查，再解析到内网——
这种攻击在第 5 步被挡住。

同理，第 4 步「主机名规则只授权公网 IP」意味着
「DNS 把白名单域名指到 `169.254.169.254`（云厂商元数据地址）」也进不来。

#### 拒绝时的行为

`_handle_session`（`egress_proxy.py:684`）：

- 不放行 → `403 Forbidden` + `egress denied`；
- 上游连不上 → `502 Bad Gateway`；
- `CONNECT`（HTTPS 隧道）→ 回 `200 Connection Established` 后双向转发；
- 普通 HTTP → 改写成 origin-form，转发前剔除 `Proxy-Authorization`
  与 hop-by-hop 头（含 `Connection` 头里显式点名的头）；
- SOCKS5 → 握手后 `CONNECT`（配置 token 时先做用户名/密码认证）；非白名单
  目标回 `0x02`，DNS 失败回 `0x04`，不支持的命令回 `0x07`。HTTP 与 SOCKS5
  在同一个 TCP/Unix 监听上按首字节自动区分。

### 3.4 显式失败，不悄悄降级

安全基线是 **deny-by-default**，且**未知/非法配置必须显式失败**：

| 场景 | 结果 |
|---|---|
| `EXECUTOR_NETWORK_MODE` 不是 `none`/`allowlist` | 后端报 `EXECUTOR_ERROR`（HTTP 500） |
| `allowlist` 模式但白名单为空 | 后端报 `EXECUTOR_ERROR` |
| `allowlist` 模式但没配代理地址 | 后端报 `EXECUTOR_ERROR` |
| `allowlist` 模式但没配隔离网络 | 后端报 `EXECUTOR_ERROR` |
| 代理地址不是 `http(s)://host:port` | Rust 侧 `invalid_request` |
| 未知 `network.mode` | Rust 侧 `invalid_request` |
| 未知沙箱后端 | Rust 侧 `invalid_request`（**不退回 Docker**） |

Python 与 Rust **各校验一次**（纵深防御）：Python 侧防「运维配错了」，
Rust 侧防「有人绕过 Python 直接调执行器」。

## 4. 边界（不做什么）

- **不做 UID/GID 级白名单**。谁能出网是**宿主级权限**，由服务端配置决定，
  模型与工具定义不能自带。
- **不支持通配符 `*`**。`*` 要么匹配一切（危险），要么什么都不匹配（无用），
  两层都直接拒绝。
- **不做 TLS 解密**。代理只看到 CONNECT 之后的隧道内容，
  看不到 HTTPS 里的主机名——**因此白名单是按 CONNECT 时的主机名判定的**，
  不依赖 SNI。
- **不代理容器之外的东西**。代理只服务执行器容器的流量。
- **代理认证是可选的**。默认不校验 `Proxy-Authorization`；设置
  `EXECUTOR_EGRESS_TOKEN` 后校验密码，用户名由执行器设为 job id（用于日志归属；
  按命令前缀收窄由服务端规则文件决定，见 §6.8）。凭据仍不会转发给目标服务器。
- **不做 DNS 缓存与连接复用**。每次请求都重新解析，
  换来的就是「判定用的 IP 就是连接用的 IP」。
- **不按租户或调用方区分白名单**。全局白名单上限由服务端配置决定；可选的
  `EXECUTOR_EGRESS_TOOL_ALLOWLISTS` 只按服务端工具名**收窄**为全局列表的子集，
  模型与工具定义不能自带或扩大白名单。

## 5. 验证

- `backend/tests/execution/test_egress_proxy.py`：纯函数单测（规则解析、
  内部地址判定、端口匹配、fail-closed 行为）+ 本地假上游的端到端
  （HTTP 与 CONNECT 两条路径都跑通）+ token 认证（HTTP 407、SOCKS5
  用户名/密码、错误密码拒绝）+ 每任务规则文件覆盖全局且缺失时拒绝。
- `backend/tests/execution/test_executor_v03.py`：默认禁网、缺白名单报错、
  缺代理报错、未知 mode 报错、归一化、CIDR/端口透传、
  **请求里确实带上了 network 与 sandbox**；按工具子集校验、命令前缀最长匹配、
  命令条目子集校验及每任务规则文件的写入/删除。
- `backend/tests/execution/test_egress_command_rules.py`：动态规则的创建、
  查询、更新、删除、静态规则优先、子集校验和管理员权限边界。
- `backend/tests/tooling/test_tool_gateway.py`：executor 结果含 `violations` 时
  写一条 `network.egress.denied` 审计记录，并写入 `network_egress_events`；
  `GET /api/v1/network-egress-events` 按 `run_id`/`tool_name`/`host` 返回事件；
  SSE 游标查询能从指定时间之后取到事件，`Last-Event-ID` 能解析到该事件的游标。
- `frontend/src/client/networkEventsStream.test.ts`：带认证的 fetch 能解析
  `network.egress.denied` SSE 帧；连接关闭后会用 `Last-Event-ID` 重连。
- `backend/tests/governance/test_retention.py`：派生网络事件按独立设置和
  批次上限清理，未过期事件保留。
- `frontend/src/features/tools/ToolsPanel.test.tsx`：打开审计详情并显示
  网络拒绝事件的 host/port、协议、方法与原因；独立网络事件页按
  `network.egress.denied` 加载并订阅推送，列表查询带当前筛选，并可继续加载下一页。
- `rust-executor/src/protocol.rs` 单测：allowlist 模式缺 proxy/缺白名单要报错、
  none 模式带白名单/代理要报错、未知 mode 要报错、通配符要报错、
  CIDR 与「主机名:端口」要透传、控制字符要拒绝、代理地址格式要校验。
- `rust-executor/src/docker.rs` 单测：none 模式保持 `--network none`、
  allowlist 模式换成预创建的隔离 egress 网络（绝不使用普通 `bridge`）且注入代理环境变量、
  **白名单明文不进容器参数**。
- `packages/sandbox` 的 Linux 测试在 CI 安装 bubblewrap + socat 后实际运行：
  bwrap 输入只读绑定、Unix socket 中继、`systemd-run` 限额（工具缺失时跳过）。

> Docker 容器出网仍没有真实端到端验证（本机没有 Docker 引擎）；bwrap 在 CI
> 已有真实执行与 Unix socket 中继测试。

## 6. 部署注意

### 6.1 代理是独立进程

它不 import `app.core.config`（只用标准库读环境变量），
所以**不会随 FastAPI 进程起停**，也不会出现在后端的服务列表里。
运维要自己保证它活着。

compose 里已经加了一个 `egress-proxy` 服务：

```yaml
egress-proxy:
  build: ./backend
  command: ["python", "-m", "app.services.execution.egress_proxy"]
  ports:
    - "${EXECUTOR_EGRESS_PUBLISH:-127.0.0.1:3128}:3128"
```

### 6.2 执行器容器怎么找到代理

compose 会创建固定名称 `agent-executor-egress` 的 `internal` 网络，并让代理同时加入
默认网络与该隔离网络。allowlist 部署设置：

```env
EXECUTOR_EGRESS_NETWORK=agent-executor-egress
EXECUTOR_NETWORK_PROXY=http://egress-proxy:3128
```

执行容器只加入 `agent-executor-egress`，不能直接访问互联网；只有双网卡的代理可以访问
上游。不要把这里改回默认 `bridge`，否则容器可以忽略 `HTTP_PROXY` 直接建立连接。

### 6.3 代理端口不要对整个网段敞开

代理默认**没有认证**，建议配置 `EXECUTOR_EGRESS_TOKEN`。默认发布地址是
`127.0.0.1`，只对宿主机可见。真要改成 `0.0.0.0`，先确认这个端口只对执行器容器
网段开放，并启用 token——否则任何能连到它的人都能借它访问白名单主机。

### 6.4 默认是关着的

`EXECUTOR_NETWORK_MODE` 默认 `none`，不配代理就完全禁网。
升级不会让任何现有部署突然开始出网。

### 6.5 bwrap / OCI 等没有 Docker 共享网络的后端

Docker 后端的 allowlist 依赖预创建的隔离网络。bwrap 和 OCI 没有这张网络，它们使用
**宿主 egress proxy 的 Unix socket**：

```env
# 宿主机上的绝对路径；沙箱内路径固定为 /run/prism/egress.sock
EXECUTOR_EGRESS_SOCKET=/abs/path/.runtime/egress/egress.sock
```

- 代理进程在同一个 `EXECUTOR_EGRESS_SOCKET` 路径上额外监听 Unix socket；TCP
  监听保留给 Docker。
- 执行器在 bwrap 沙箱内只读 bind 该 socket，并启动 `socat` 把
  `127.0.0.1:3128`（HTTP）和 `127.0.0.1:1080`（SOCKS5）转到它；沙箱的
  network namespace 仍没有外部网卡。
- 由于协议层目前仍要求 allowlist 请求带 `proxy` / `egress_network`，bwrap
  部署也要保留这两项配置；但 bwrap 实际不读 `egress_network`，也不使用
  `proxy` 的 TCP 地址，而是使用上面的 socket。
- 缺少 socket、socket 不是 Unix socket、或宿主没有 `socat` 时显式失败，
  不退回禁网。
- socket 目录必须只允许执行器用户访问（建议 `0700`）；即使设置 token，目录权限
  仍是第一道边界，不能把它放到 world-writable 目录。
- compose 提供一个**默认不启动**的可选服务 `egress-proxy-host`（profile
  `host-egress`），把宿主机目录挂到容器的 `/run/prism` 并在其中创建 socket：

  ```bash
  mkdir -p .runtime/egress && chmod 700 .runtime/egress
  export EXECUTOR_EGRESS_SOCKET_DIR="$PWD/.runtime/egress"
  export EXECUTOR_EGRESS_UID="$(id -u)"
  export EXECUTOR_EGRESS_GID="$(id -g)"
  docker compose --profile host-egress up -d egress-proxy-host
  ```

  容器内 `EXECUTOR_EGRESS_SOCKET` 固定为 `/run/prism/egress.sock`；宿主机
  backend/.env 配的是上面的绝对路径。服务以 `EXECUTOR_EGRESS_UID/GID` 运行，
  以便 socket 属于运行 executor 的宿主用户；默认 `1000:1000`。它不发布 TCP
  端口，宿主 executor 只通过挂载目录里的 socket 访问代理；拒绝事件默认写到
  同一目录的 `.runtime/egress/egress-events.jsonl`。该 profile 还把规则目录设为
  `/run/prism/rules`；启用按工具收窄时，宿主机 backend 配置
  `EXECUTOR_EGRESS_RULES_DIR=/绝对路径/.runtime/egress/rules`，backend 会在该共享
  目录下写每任务规则文件。
- **OCI 也支持同一套 socket 中继**，前提是 rootfs 内安装了 `socat` 且存在
  `/bin/sh`。OCI 配置会把 `/run/prism` 挂成 tmpfs，再只读 bind 宿主 socket；
  沙箱内仍通过 `socat` 监听 `127.0.0.1:3128`。缺少这些工具时 OCI allowlist
  会显式失败。已在 runc/crun 的 rootless + network namespace 路径手工验证；
  rootful 与 `systemd-run` 限额组合尚未单独验证。

### 6.6 可选代理认证

设置共享 token 后，HTTP 与 SOCKS5 都会要求认证：

```env
EXECUTOR_EGRESS_TOKEN=<random-shared-secret>
```

- 代理进程和执行器必须看到同一个值；后端 `executor_egress_token` 会通过子进程环境传给 executor。
- HTTP 使用 `Proxy-Authorization: Basic <job-id>:<token>`；SOCKS5 使用用户名/密码认证，密码同样是 token。
- 执行器把 job id 作为用户名，代理日志中的 `user=<job-id>` 可用于定位任务；它本身不是按命令白名单，按工具/命令前缀收窄见 §6.8。
- token 会进入沙箱内的代理 URL，因此沙箱负载本身可以读到它；认证目的是阻止未授权的本地进程使用代理，而不是隔离同一个沙箱内的进程。
- 未配置 token 时行为与之前一致；生产环境建议设置 token，并配合 `0700` 的 socket 目录与 `127.0.0.1` 发布地址。

### 6.7 结构化拒绝事件

配置 `EXECUTOR_EGRESS_EVENT_LOG=/path/events.jsonl` 后，代理对**策略拒绝**的
HTTP/SOCKS5 请求追加一行 JSON：

```json
{"type":"egress_denied","time":"2026-...Z","protocol":"http","method":"GET","user":"job-1","host":"192.0.2.1","port":80,"reason":"not-allowlisted"}
```

- 只在代理按白名单拒绝目标时写入；认证失败、连接上游失败不写入这个文件。
- `user` 是执行器注入的 job id；未启用 token 认证时为空。
- 写入失败只记录代理日志，不会把原本的 403/0x02 响应改成其他错误。
- 文件采用追加写入，不自动轮转；部署时需要管理大小和权限。
- **任务结果**：执行器在任务开始前记录文件偏移，结束后只读新增内容，按
  `user == job_id` 过滤后写入结果的 `violations` 数组（最多 100 条，最多读
  1 MiB）。该字段要求 `EXECUTOR_EGRESS_TOKEN` 已配置；未配置 token 时事件仍可
  作为审计文件存在，但没有可信的 job 归属。
- Python 侧把 `violations` 解析为 `ExecutorRun.violations`；工具结果中有事件时
  会带出 `violations` 字段。
- 工具成功执行且结果是 executor 结果时，gateway 会写一条 `AuditLog`：
  `action=network.egress.denied`、`resource=tool:<name>`、`decision=deny`，
  `detail` 包含 `run_id`、`invocation_id`、`count` 和完整 `violations` 列表；
  同时把每条 violation 写入派生表 `network_egress_events`（通过 `audit_log_id`
  关联聚合审计记录）。该表不参与审计哈希链，审计记录仍是权威来源；迁移为
  `d4e5f6a7b8c9_add_network_egress_events`。派生表可用独立的
  `NETWORK_EVENT_RETENTION_DAYS` 清理（默认 0 关闭，按 `retention_batch_limit`
  分批，先写 `data.delete` 审计）；它不会清理 `audit_logs`。
- 现有工具审计面板能按动作/资源看到该记录，点击「详情」会展示审计字段，并对
  `violations` 逐条展示协议/方法、`host:port`、原因、job id 和时间。工具中心另有
  「网络拒绝事件」页，读取 `GET /api/v1/network-egress-events`（支持 `run_id`、
  `tool_name`、`host` 精确筛选和分页，前端当前取最新 50 条）并直接展示结构化事件。
  `GET /api/v1/network-egress-events/stream` 通过 SSE 推送连接后新增的事件
  （每秒轮询数据库，跨 worker 可用；前端用带 Authorization 的 fetch 读取，不用
  EventSource），支持与列表接口相同的 `run_id`/`tool_name`/`host` 筛选。页面收到
  事件后会去重并插入列表顶部。客户端断线后自动重连并按指数退避等待，重连时带
  `Last-Event-ID`；后端按该事件重新定位游标，只补发之后的事件。若
  `Last-Event-ID` 不存在或已清理，则从当前时间重新开始。网络事件页提供主机、工具名
  和运行 ID 筛选，应用筛选后会同时重载列表并重启对应订阅；列表先加载最新 50 条，
  可以通过「加载更多」按当前筛选分页追加，实时事件到达时按 id 去重并插入顶部。
- compose 默认关闭主 `egress-proxy` 的事件文件（避免把宿主机路径带进容器）；
  需要一个容器内路径并自行挂卷时，用 override 文件设置
  `EXECUTOR_EGRESS_EVENT_LOG`，例如 `/var/log/prism/egress-events.jsonl`。

### 6.8 按工具/命令前缀收窄与每任务规则文件

全局 `EXECUTOR_EGRESS_ALLOWLIST` 是上限。可选的
`EXECUTOR_EGRESS_TOOL_ALLOWLISTS` 按工具名选择全局列表的**子集**；
`EXECUTOR_EGRESS_COMMAND_ALLOWLISTS` 再按命令前缀收窄：

```env
EXECUTOR_EGRESS_ALLOWLIST=api.example.com,docs.example.com
EXECUTOR_EGRESS_TOOL_ALLOWLISTS={"run_shell":"api.example.com,docs.example.com"}
EXECUTOR_EGRESS_COMMAND_ALLOWLISTS={"run_shell":[{"prefix":"git push","allowlist":"api.example.com"},{"prefix":"git ","allowlist":"docs.example.com"}]}
EXECUTOR_EGRESS_RULES_DIR=/path/to/shared/rules
EXECUTOR_EGRESS_TOKEN=shared-secret
```

- 工具条目只能是全局列表里已经存在的精确条目；任何超出全局列表的规则都会在
  task 开始前报错，不会静默放宽。工具名不在映射里时使用全局列表。
- 命令条目的 `allowlist` 必须是**当前工具白名单**的子集；配置非法、格式不对或
  前缀为空会在 task 开始前报错。命令先 `lstrip` 再匹配，多个前缀命中时**最长
  前缀**生效。没有命中时沿用工具白名单。
- 命令前缀来自服务端配置，仍然不是模型可提交的策略；它匹配 executor 工具收到的
  `command` 字符串。`command` 为空时不命中。
- 配置了工具或命令映射时，必须同时配置 `EXECUTOR_EGRESS_RULES_DIR` 与
  `EXECUTOR_EGRESS_TOKEN`；backend 会在任务开始前把最终生效列表原子写入
  `<rules_dir>/<job_id>.rules`，任务结束后删除。
- 代理配置了同一个规则目录后，会按认证用户名（job id）读取规则文件；
  **文件缺失、不可读或没有合法规则时直接拒绝**，不退回全局列表。
  因此规则目录、token 与 backend 必须一起配置；只配置代理目录而 backend 不写文件
  会使所有 allowlist 请求被拒。
- 规则目录需要 backend 与代理共享；容器部署时两边路径可以不同，例如 backend 用
  宿主机 `.runtime/egress/rules`，代理容器用 `/run/prism/rules`。目录应由 backend
  用户拥有，权限建议 `0700`。
- 这仍是**服务端策略**：调用方不能自带规则，命令前缀也不能申请比当前工具白名单
  更宽的目标。进程崩溃可能留下规则文件，但 job id 唯一，且文件仍只包含全局列表的子集。
- **动态命令规则**：设置 `EXECUTOR_EGRESS_DYNAMIC_RULES_ENABLED=true` 后，可通过
  需要 `WRITE_POLICY` 权限的 API 在运行中注册、更新、停用或删除按工具的命令前缀规则：
  `GET/POST /api/v1/egress-command-rules`、`PATCH/DELETE
  /api/v1/egress-command-rules/{rule_id}`。规则按租户保存于
  `egress_command_rules` 表，创建/更新/删除写审计；每条规则仍必须是当前工具白名单
  的子集，匹配时沿用 `lstrip` 与最长前缀规则。
- 静态 `EXECUTOR_EGRESS_COMMAND_ALLOWLISTS` 优先：如果某工具在静态配置里有条目，
  该工具的动态规则不会生效，API 也会以 409 拒绝新建或修改，避免通过动态规则绕过
  静态上限。只有静态配置没有该工具时，启用的动态规则才参与收窄。
- 动态规则也需要配置 `EXECUTOR_EGRESS_RULES_DIR` 与 `EXECUTOR_EGRESS_TOKEN`；
  修改在下一个 executor 任务生效，停用或删除后该规则不再参与匹配。当前规则修改
  通过 DB 做，不写入已有的 per-job 规则文件；运行中的任务不会被中途改写。

设计原因和与 srt 的对照见
[sandbox-runtime-reference.md](sandbox-runtime-reference.md)。
