# Firecracker 微虚拟机后端

<!-- acceptance: firecracker-microvm status: implemented_pending_env -->
验收状态：**端到端未在真实 KVM 上验证**（[验收证据](../../acceptance/evidence/firecracker-microvm.md)）

> 对标对象：Octop「沙箱运行时可替换（gVisor / Firecracker）」（V0.3 Execution 补齐项）
> 状态：**已实现**（docker / gVisor / Firecracker 三者可选；Firecracker 未在真实 KVM 上跑过，见 §5）
> 目标版本：V0.3

## 1. 问题

V0.3 的沙箱后端抽象只解决了「容器运行时怎么换」：`docker` 与 `gvisor`
共用一段 `docker run` 参数，区别只有 `--runtime=runsc`。这条路径的天花板是
**共享宿主机内核**——容器逃逸漏洞直接等于宿主沦陷。

对「跑模型生成的代码」这种场景，需要的是 microVM：独立内核、独立内存、
硬件虚拟化边界。而 Firecracker 无法用「多一个 docker 参数」接进来：

| | Docker / gVisor | Firecracker |
|---|---|---|
| 启动 | `docker run` | 拉起 VMM，引导内核 + initramfs |
| 文件 | `-v` 挂载 workspace | 没有共享文件系统 |
| 命令 | 命令行末尾 | 必须进 guest 才能执行 |
| 输出 | 容器 stdout/stderr | 只能从 guest 里取 |
| 收尾 | `docker kill` | 销毁 VM |

所以「把 Firecracker 塞进 `SandboxBackend::build_args`」是不可能成立的：
那个方法的返回值是 docker 参数，而 microVM 一个参数都用不上。

## 2. 根因

上一轮的设计把「参数怎么拼」抽象成了 trait，这是对的；但**默认了执行模型只有一种**。
Firecracker 换掉的不只是参数，还有整个执行模型：谁执行命令、输出从哪来、
产物怎么回、超时怎么收尾。

如果硬扩 trait，会得到两种坏结果之一：

1. 每个容器后端都被迫实现 `boot_vm` / `run_in_guest` 之类用不到的钩子；
2. trait 退化成「能执行任意东西」，超时、产物收集、日志流在每个后端重复一遍。

## 3. 方案

### 3.1 两类执行模型，一个枚举分派

`sandbox.rs:71` 用 `Backend` 枚举把两类后端分开：

```rust
pub enum Backend {
    Container(Box<dyn SandboxBackend>),  // docker / gvisor：拼参数
    MicroVm(FirecrackerBackend),         // firecracker：自己的 VM 驱动
}
```

`Backend` 对 `main.rs` 只暴露三件事：名字、`ready()`（`--check` 用）、
`preflight()`（可读的不可用原因）。`docker.rs:246` 的 `run_with_backend`
是分岔点：容器走原来的 `execute`，微虚拟机走 `firecracker::execute`。
分岔之后两者共享的只有结果契约与「`<workspace>/output/` 是产物目录」这个约定。

**容器 trait 保持原样不变**（`sandbox.rs:26`）：新增 `Backend::container()`
返回 `Option<&dyn SandboxBackend>`，微虚拟机返回 `None`。调用方必须显式判断，
不能 `Option` 兜底成「随手当 docker 跑」。

### 3.2 控制通道：vsock，一行一个 JSON

宿主与 guest 之间只走 virtio-vsock（`firecracker.rs:575` 起的 `unix` 模块）：

```text
宿主                                     guest (initramfs)
 spawn firecracker --no-api --config-file vm.json
 │── CONNECT 52 ──▶ unix socket（Firecracker 的 vsock 代理）
 │                      ──▶ guest accept()
 │── {"schema_version":"1","argv":[...],"inputs":[...]} ──▶
 │◀── {"kind":"log","stream":"stdout","text":"..."}      │
 │◀── {"kind":"result","exit_code":0,"artifacts":[...]}   │
 kill / poweroff
```

几个刻意的选择：

- **宿主发起连接**。Firecracker 的 vsock 只支持宿主连 guest（`CONNECT <port>`），
  guest 主动连宿主（CID 2）没有实现。所以 guest 里是 `bind` + `accept`，
  用户代码也**没有回连宿主的通道**——这算一个额外收益。
- **不挂块设备**（`vm_config` 里 `drives: []`）。workspace 不落磁盘：
  输入文件在请求里内联传过去，产物在结果里内联传回来。
  这样不需要宿主有 `mkfs.ext4`、不需要 `mount`、也没有 ext4 损坏这类失败模式。
- **一行一个 JSON**（与执行器自身的 NDJSON 一致）。日志文本里的换行由 JSON 转义，
  不需要另造长度前缀协议。

### 3.3 资源与引导参数不从请求里来

`vm_config`（`firecracker.rs:283`）只从**宿主配置**取内核、initramfs、启动参数，
从请求里只取两样东西：`cpus`（四舍五入成 vCPU，夹到 `1..=8`）与 `memory_mb`（下限 64 MiB）。

`image` 字段在微虚拟机后端里**不参与执行**：镜像由宿主配置决定，请求改不了。
这和网络策略、后端选择是同一个原则——「用哪个内核/根文件系统」是宿主权限。

### 3.4 网络：只有 none，白名单显式拒绝

microVM 不配 virtio-net，默认就是断网。`check_network`（`firecracker.rs:262`）
在**启动 VM 之前**拒绝 `allowlist`：

> Firecracker 后端没有 virtio-net，暂不支持网络白名单（出口代理）；请改用 docker / gvisor……

静默忽略会让运维以为工具经代理受控出网，实际断网；静默加 bridge 更糟，
等于给 microVM 开一张不受控的网卡。两种都比报错严重。

### 3.5 输入与产物：复用既有安全规则

| 方向 | 上限 | 校验 |
|---|---|---|
| 输入（宿主 → guest） | 总量 8 MiB（`MAX_INPUT_BYTES`） | 协议层已校验来源是普通文件、目标在 `/workspace` 下 |
| 产物（guest → 宿主） | 单文件 `max_artifact_bytes`、数量 `max_artifacts`、线路总量 64 MiB | 必须位于 `output/` 下、POSIX 相对路径、不含 `..`/盘符/反斜杠（`artifact_target`，`firecracker.rs:430`） |

guest 侧收集产物时同样跳过软链、限深度 8、限总量（`guest.rs` 的 `collect_artifacts`）。
宿主落盘后再由 `artifacts::collect` 扫描一遍——**两条路径的产物约定完全一致**，
Docker 与 Firecracker 对上层是同一个契约。

### 3.6 超时：宿主销毁 VM，不在 guest 里计时

`execute` 用一个总预算（`VmLimits.timeout`）：引导 + 执行 + 收产物都算在里面。
到点直接杀 firecracker 进程（`VmProcess` 的 `Drop` 兜底），返回 `timeout`。
guest 里不设计时器——进程被挂起时钟不可信，而且「宿主杀 VM」比「guest 自杀」彻底。

### 3.7 错误语义

| 情况 | 结果 |
|---|---|
| 未知后端 | 协议层 `invalid_request`（`protocol.rs:390` 只接受三个名字） |
| 缺内核 / initramfs / `/dev/kvm` / 二进制 | `sandbox_unavailable`，消息直接写缺哪个环境变量 |
| 网络策略是 allowlist | `sandbox_unavailable`，启动 VM 之前就拒 |
| guest 起不来（vsock 连不上） | `sandbox_unavailable`，附串口日志尾部 |
| guest 里命令退出码非 0 | `failed` + 真实退出码（被信号杀掉按 128+N） |
| 请求本身不合法（argv 空等） | `invalid_request` |

**没有「退回 Docker」这条路。** 后端不可用就显式失败，
否则运维会以为自己在用 microVM，实际跑的是共享内核的容器。

### 3.8 部署：三件套

```bash
# 1) 造 initramfs（内含 static agent + busybox + /init）
bash scripts/build-firecracker-initramfs.sh \
    --kernel /var/lib/fc/vmlinux.bin \
    --busybox /usr/bin/busybox \
    --out /var/lib/fc

# 2) 配环境变量
export AGENT_EXECUTOR_FC_KERNEL=/var/lib/fc/vmlinux.bin
export AGENT_EXECUTOR_FC_INITRD=/var/lib/fc/initramfs.cpio.gz
export EXECUTOR_SANDBOX_BACKEND=firecracker

# 3) 验证
agent-executor --check      # sandbox_backends 里 firecracker 应为 available: true
bash scripts/firecracker-e2e.sh
```

`--check` 的 `sandbox_backends` 会把三个后端都列出来，Firecracker 的可用性
走的是完整 preflight（二进制 + KVM + 镜像文件），不是「猜」。

## 4. 边界（不做什么）

- **不支持网络白名单**。microVM 没有 virtio-net，白名单要另做一套
  （TAP 设备 + 宿主侧过滤），不属于「换后端」这一轮。
- **不支持块设备 / 持久盘**。workspace 每次都是新的，执行完就销毁。
- **不做 jailer**。jailer 是宿主侧的额外加固（chroot + 降权 + 命名空间），
  和「选哪个后端」正交；需要时用 `AGENT_EXECUTOR_FC_BIN` 指到包装脚本即可。
- **不支持 guest 主动连宿主**。这是 Firecracker 的限制，也正好是安全收益。
- **不做快照 / 预热池**。每次执行冷启动一个 VM，启动开销在百毫秒量级，
  预热池会让「一次执行一个 VM」的清理语义变复杂。
- **不在 guest 里做超时**。理由见 §3.6。
- **不按租户/按工具选后端**。后端仍是服务级配置。

## 5. 验证

单测（`cargo test` 共 61 条，本功能新增 16 条：firecracker 11、hex 3、protocol 1、sandbox 1）：

- 协议层接受 `firecracker`、拒绝未知后端（`protocol.rs`）；
- 后端选择：`Backend::container()` 对微虚拟机返回 `None`（`sandbox.rs`）；
- `vm_config` 的资源映射、`drives` 为空、不含请求里的镜像名（`firecracker.rs`）；
- vCPU 夹取（0.2 → 1，64 → 8，NaN → 1）；
- 白名单在启动 VM 前被拒（`#[tokio::test]`）；
- 产物路径拒绝 `..`、绝对路径、`output/./x`、反斜杠、盘符；
- 帧结构 serde 往返、命令拆分、缺配置的可读错误。

跨平台类型检查：`cargo check --target x86_64-unknown-linux-gnu`
（本机是 Windows，靠这一步保证 unix 分支与 guest agent 能编译）。

脚本（需要 Linux + KVM，未在本机执行）：

- `scripts/build-firecracker-initramfs.sh`：编 static agent、打 initramfs；
- `scripts/firecracker-e2e.sh`：真起 VM、跑命令、断言日志与产物；
- `scripts/firecracker-smoke.sh`：只验证内核能引导（更早的最小冒烟）。

> **本机没有 KVM，也没有 Firecracker。** 以上协议、参数、错误路径都是单测级别验证，
> 真实 microVM 的引导、vsock 握手、产物回传**没有在本机跑过**。
> 第一次在支持 KVM 的机器上跑，请先执行 `scripts/firecracker-smoke.sh`，
> 再执行 `scripts/firecracker-e2e.sh`。

## 6. 升级注意

协议版本没有变（仍是 `schema_version = "2"`），新增的只是 `sandbox.backend`
的一个合法取值。但旧执行器会拒绝这个取值（`check_sandbox` 只认 docker / gvisor），
所以顺序仍然是：先升 Rust 二进制，再改 `EXECUTOR_SANDBOX_BACKEND`。
改早了会以 `sandbox_unavailable` 显式失败，不会悄悄跑 Docker。
