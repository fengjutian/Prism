# 执行器网络白名单

> 对标：Octop 的 `infra/agents/security/tool_guard_rules.py`（工具侧网络约束）
> 状态：**已实现**
> 目标版本：V0.3

## 1. 要解决什么

隔离执行器默认 `--network none`——容器完全断网。这是最安全的默认，但也是最没用的默认：
真实任务里工具经常需要访问特定的目标（拉一个依赖、调一个内部 API、下载一个数据集）。

如果为了「能出网」把容器放进普通网络，那就等于把整个宿主网络暴露给沙箱里的代码——
容器里跑的是模型生成的命令，它能连到哪，直接决定了攻击面有多大。

## 2. 根因

「能不能出网」是一个二元选择，但真实需求是**「能到哪几个目标」**。
Docker 本身没有「只允许这些域名」的原生能力——`--network` 只能选网络，
白名单必须在**流量路径上**实现。

## 3. 方案

容器仍然与外部隔离，但它指向一个**受控的出口代理**：所有出网请求都要过代理，
代理按白名单逐条判定。

```
backend/app/services/execution/egress_proxy.py    出口代理：规则解析、DNS 解析、目标判定
rust-executor/src/docker.rs             容器侧：--network none 或指向代理
rust-executor/src/protocol.rs           协议：network 策略字段（none / allowlist）
```

两种模式：

| 模式 | 容器网络 | 出网 |
|---|---|---|
| `none`（默认） | `--network none` | 完全断网 |
| `allowlist` | 指向出口代理 | 只允许白名单里的目标 |

关键取舍：

- **白名单在 Python 侧把关**（`EXECUTOR_NETWORK_ALLOWLIST`），Rust 侧只负责执行策略；
- **`host` 永禁**：容器访问宿主机的回环地址等于绕过沙箱，直接禁掉；
- **内网地址默认禁**：`10/8`、`172.16/12`、`192.168/16`、`127/8`、`169.254/16` 等
  私有段不解析、不放行——除非白名单里显式写了 CIDR 规则；
- **白名单不下发给容器**：容器的环境变量里没有白名单内容，
  避免容器内的代码反过来读出「哪些目标是允许的」。

## 4. 配置

| 配置 | 默认 | 说明 |
|---|---|---|
| `EXECUTOR_NETWORK_MODE` | `none` | `none` / `allowlist` |
| `EXECUTOR_NETWORK_ALLOWLIST` | 空 | 逗号分隔；支持 `host[:port]` 与 `cidr` |
| `EXECUTOR_NETWORK_PROXY` | 空 | 出口代理地址；`allowlist` 模式下必填 |
| `EXECUTOR_EGRESS_NETWORK` | 空 | 只包含执行容器与出口代理的预创建隔离 Docker 网络；`allowlist` 模式下必填 |

`allowlist` 模式但没配代理或隔离网络 → 启动即报错（500），不静默退化成普通 bridge、断网或放行。

## 5. 边界

- **只管容器出网**，不管 Python 侧进程的网络（宿主进程本来就有网络）。
- **DNS 解析在代理侧做**：容器不自己解析目标域名，避免 DNS rebinding。
- **端口默认只放行 80/443**，其余要显式写 `host:port`。
- **不做内容级过滤**：白名单管的是「能连到哪」，不是「能传什么」。

## 6. 测试

- Rust 侧（`rust-executor/src/docker.rs`）：`none` 模式必须带 `--network none`；
  `allowlist` 模式**不得**再带 `--network none`，且白名单不下发到容器环境变量。
- Python 侧（`backend/tests/execution/test_executor_policy.py`）：模式解析、白名单解析、
  内网地址判定、`host` 永禁。

## 7. 明确不做

- **不做域名类别控制**（比如「只允许 *.gov.cn」）——那需要一套分类表，维护成本高于收益。
- **不做按工具区分网络策略**：策略粒度在 policy engine，不在执行器。
- **不做 TLS 中间人**：代理只看目标，不解密内容。
- **不做「默认放行内网」**：内网默认禁，白名单显式开。
