# 执行器网络白名单

> 对标：Octop 无自研隔离后端（它的"沙箱"是 `opensandbox` SDK 的薄适配层，
> `infra/backend/opensandbox_deps.py`），所以这一项是净增能力
> 状态：**已实现**

配套：[执行器输入文件挂载](executor-input-mounts.md)（另一个执行器侧的边界）。

## 1. 问题：只有"全禁"和"全开"两个档

隔离执行器此前把 `--network none` 硬编码在参数拼装里
（`rust-executor/src/docker.rs`）。安全，但只有两个档：

- 全禁网：需要调外部 API 的工具**根本用不了**；
- 全开网：一旦放开，容器能连到宿主机的所有可达地址——
  云元数据服务（`169.254.169.254`）、内网数据库、其它租户的服务……

中间没有档位。而"按目标划分"是刚需：有的工具要出网调天气 API，
有的工具（处理上传文件、跑离线计算）必须继续禁网。

## 2. 根因：网络不是「能不能开」，是「开哪个」

平台缺的不是开关，是**受控的选择**。

三个约束决定了方案形状：

**① Docker 原生只能选网络，不能选域名。**
`docker run --network` 接受的是网络名或模式（`none` / `bridge` / `host`），
没有"只允许访问 example.com"这种参数。域名级过滤要靠网关做出口过滤，
或者靠宿主机侧的 iptables/nftables——后者需要 NET_ADMIN，容器里我们
`--cap-drop ALL`，做不了。

**② `host` 网络必须永久禁止。**
`--network host` 让容器直接接入宿主机的网络栈，能访问宿主机所有端口——
只读根文件系统、cap-drop、禁网这些边界**全部形同虚设**。
它不该是"白名单里的一个名字"，而是根本不该出现的开关。

**③ 租户不该能自己开网。**
网络是沙箱逃逸与数据外泄的主要通道。谁能开网，决定了这份能力是不是安全。
所以白名单必须是**平台级**（运维配置），工具只能在白名单里挑——
和镜像白名单同一套信任级别。

## 3. 方案：平台白名单 + 工具挑一个 + host 永禁

### 3.1 两个配置面

| 面 | 在哪 | 谁定 | 作用 |
|---|---|---|---|
| 平台白名单 | `EXECUTOR_NETWORK_ALLOWLIST`（环境变量，逗号分隔） | 运维 | 允许哪些网络名 |
| 工具选择 | 工具的 `config.network` | 租户（管理员） | 这个工具用哪个网络 |

规则：

- `config.network` 缺省 → `none`（完全禁网），**与既有行为完全一致**；
- 白名单**为空** → 除了 `none` 谁都不许用（默认就是完全禁网）；
- 白名单非空 → 只有清单里的网络名可用；
- `host` → **永远拒绝**，白名单写了也不行。

### 3.2 校验做两遍

**注册时**（`backend/app/api/tool_routes.py:180`）——配置错误当场暴露，
而不是等到某次调用才失败。

**执行时**（`backend/app/services/tool_executor.py:240`）——**这一遍不能省**。
白名单可能被运维收紧；只校验注册的话，已经注册的老工具会继续用网，
"收紧白名单"这个动作就变成了空操作。

### 3.3 校验逻辑

`backend/app/services/executor_policy.py:120` 的 `validate_network`：

- 名称格式：字母数字开头，只允许 `. _ -`，长度 ≤ 64
  （不能以 `-` 开头——否则 docker 把它当选项，`--network --rm` 这种就进去了）；
- `host` 在格式校验**之前**就被拒（`executor_policy.py:35`）；
- 白名单外的网络 → `policy_denied`（403）。

Rust 侧有一份**独立实现**（`rust-executor/src/protocol.rs:328` 的 `check_network`），
做同样的格式校验和 `host` 拒绝。两边都做，是因为执行器是独立进程、
不信任上游——这一层是最后一道闸。

### 3.4 协议与向后兼容

`ExecutionRequest` 新增可选字段 `network`
（`rust-executor/src/protocol.rs:105`），`Job` 里是解析后的最终值。

**Python 侧只在真的要联网时才发这个字段**
（`backend/app/services/executor_client.py:169`）：

```python
if network and network != "none":
    payload["network"] = network
```

原因是 Rust 侧 `ExecutionRequest` 标了 `deny_unknown_fields`——
**旧二进制见到多出来的字段会拒绝整个请求**，表现为
`error_code=executor_error`（不是字段错误，是整个请求被拒）。
不请求网络时字段整个不出现，老执行器照常工作，滚动升级不用停机。

> 反过来说：**新后端配旧二进制会挂**。升级顺序必须是先换 `agent-executor`
> 二进制，再上新后端。这条有测试守着（见 §6）。

### 3.5 落到 Docker

`rust-executor/src/docker.rs:109` 把硬编码的 `"none"` 换成 `job.network`：

```rust
"--network".into(),
job.network.clone(),
```

## 4. 边界：平台管得了什么，管不了什么

**管得了**：容器挂到哪个 Docker 网络。这是真边界——它决定了容器
能不能出网、落在哪个网络命名空间里。

**管不了**：那个网络里能访问哪些地址。Docker 没有这个概念。

所以真实部署里，运维要做的是：

1. 建一个**专供执行器用**的 Docker network；
2. 在那个网络的网关上做出口过滤（只放行需要的域名/端口）；
3. 把这个网络名写进 `EXECUTOR_NETWORK_ALLOWLIST`；
4. 需要联网的工具在 `config.network` 里挑它。

**平台不代做出口过滤**——那需要宿主机特权，平台也做不对。

另外两条边界：

- **工具定义里带 network 不会自动放行**。`config.network` 只是"申请"，
  白名单说了算。
- **执行时校验用的是当前的白名单**，不是注册时的快照。

## 5. 明确不做

- **不做域名级白名单**。Docker 原生做不到；要做得靠网关/iptables，
  那是运维的事，平台不假装能做（见 §4）。
- **不做按租户配置网络**。网络是安全边界，不能由租户自己开。
- **不做 `host` 的任何变通**。没有"仅 host 但加过滤"这种东西。
- **不改 `schema_version`**。新增的是可选字段，老请求照样被新二进制接受；
  协议形状变了才升版本。
- **不做网络策略的审计留痕扩展**。现有的工具调用审计已经记录了
  `config`，够追溯用；不另开一套。

## 6. 实现位置

| 关注点 | 位置 |
|---|---|
| 平台侧校验与白名单 | `backend/app/services/executor_policy.py` `validate_network` |
| 注册时校验 | `backend/app/api/tool_routes.py` `_assert_executor_config` |
| 执行时校验 | `backend/app/services/tool_executor.py` `_execute_executor` |
| 请求拼装（向后兼容的关键） | `backend/app/services/executor_client.py` `ExecutorClient.run` |
| 协议字段与格式校验 | `rust-executor/src/protocol.rs` `ExecutionRequest.network` / `check_network` |
| Docker 参数 | `rust-executor/src/docker.rs` `build_args` |
| 配置项 | `backend/app/core/config.py` `EXECUTOR_NETWORK_ALLOWLIST` |
| 前端 | `frontend/src/panels.tsx` 工具注册表单的网络输入框 |

## 7. 测试

**Rust（31 条）**：

- 网络名默认 `none`；正常名字（`corp-net` / `bridge` / `net_1.local`）接受；
- `host` 拒绝；以 `-` 开头、含非法字符、过长一律拒绝；
- `build_args` 用的是配置的网络，默认仍是 `--network none`。

**Python（19 条）**：

- `validate_network` 的各种情形；
- 注册时：白名单外的网络 403、`host` 403、白名单内的接受、不声明网络的
  行为不变；
- 执行时：**白名单收紧后老工具立刻失效**；
- 请求确实带上了网络；**不请求网络时字段整个不出现**（老执行器兼容）；
- 真实 Rust 二进制 × 假 docker：协议新增的 `network` 字段能被接受
  （升级顺序的守门人）。

负例已验证：去掉执行时校验 → 「白名单收紧后老工具失效」变红；
放过 `host` → 两条 host 用例变红；连 `none` 也带上字段 → 「不请求网络时
字段不出现」变红。
