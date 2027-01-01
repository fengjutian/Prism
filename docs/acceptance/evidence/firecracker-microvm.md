# Firecracker microVM 沙箱后端 · 验收证据

- 验收结论：待验证
- 口径：代码已落地，但端到端没在真实 KVM 上跑通前，文档里不得写「完整验收通过」。

## real-kvm-e2e · 在真实 Linux + KVM 主机上跑通 microVM 端到端

- 状态：待验证
- 原因：需要一台带 `/dev/kvm` 的 Linux 主机与已安装的 firecracker；当前开发机是 Windows 11，没有 KVM，也没有可用的远程主机。
- 前置：Linux 主机（已开 KVM）、firecracker 已安装、`/dev/kvm` 可读写、镜像已构建、`EXECUTOR_SANDBOX_BACKEND=firecracker` 可配置。
- 复现命令：`docker compose` 之外，直接起后端并把执行器后端切到 firecracker，跑一条会触发 microVM 的工具调用。
- 影响面：目前只有单测覆盖配置解析与 vsock 通道的协议层；真实内核启动、镜像内进程生命周期、网络命名空间都还没有被验证过。
